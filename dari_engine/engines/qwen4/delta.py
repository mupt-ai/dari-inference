"""A Gated DeltaNet layer between its two matrix reads, in three launches.

The rows of a forward are a chain or a tree; the rule reads the committed
state once and walks the rows in order (see metal/delta_rule.metal).
"""

import mlx.core as mx

from . import int8
from .experts import shader
from .weights import matrix_accelerator

_prepare = mx.fast.metal_kernel(
    name="qwen4_delta_prepare",
    input_names=["history", "back", "conv"],
    output_names=["qkv"],
    source=shader("delta_prepare.metal"),
)

_rule = mx.fast.metal_kernel(
    name="qwen4_delta_rule",
    input_names=["S", "qkv", "beta", "cum", "kk", "kq", "within"],
    output_names=["delta", "out", "states"],
    source=shader("delta_rule.metal"),
)

_walk = mx.fast.metal_kernel(
    name="qwen4_delta_walk",
    input_names=["sk", "sq", "v", "beta", "cum", "kk", "kq", "within"],
    output_names=["delta", "out"],
    source=shader("delta_walk.metal"),
)

_out = mx.fast.metal_kernel(
    name="qwen4_delta_out",
    input_names=["out", "z", "norm"],
    output_names=["gated"],
    source=shader("delta_out.metal"),
)

_few = mx.fast.metal_kernel(
    name="qwen4_delta_few",
    input_names=[
        "S", "kept", "read", "back", "conv", "within", "dt", "rate", "norm",
    ],
    output_names=["gated", "keys", "deltas", "decays"],
    source=shader("delta_few.metal"),
)  # fmt: skip

_few_mma = mx.fast.metal_kernel(
    name="qwen4_delta_few_mma",
    input_names=[
        "S", "kept", "read", "back", "conv", "within", "dt", "rate", "norm",
    ],
    output_names=["gated", "keys", "deltas", "decays"],
    source=shader("delta_few_mma.metal"),
)  # fmt: skip

_fold = mx.fast.metal_kernel(
    name="qwen4_delta_fold",
    input_names=["S", "keys", "deltas", "decays", "path", "last"],
    output_names=["state"],
    source=shader("delta_fold.metal"),
)


def few(S, kept, read, back, conv, within, dt, rate, norm, dims):
    """A layer for a few rows in one launch: the gated output [R, VH * VD]
    and `state(path)`, the state after the rows of a path from the root.
    `read` is the rows' whole input projection, `kept` the filter's state.

    Writing the state after every row cost more than the rest of the layer
    from a few rows on (a megabyte a row and layer, of which one is kept):
    the kernel hands back what any of them is made of, and `state` folds the
    one the committed path ends at."""
    kh, kd, vh, vd = dims
    count = read.shape[0]
    shape = [("KH", kh), ("KD", kd), ("VH", vh), ("VD", vd), ("R", count)]
    kernel = _few_mma if (3 <= count <= 16 and kd == 128 and vd == 128) else _few
    gated, keys, deltas, decays = kernel(
        inputs=[S, kept, read, back, conv, within, dt, rate, norm],
        template=[*shape, ("TAPS", conv.shape[1])],
        grid=(vd * vh, 1, 1),
        threadgroup=(vd, 1, 1),
        output_shapes=[(count, vh * vd), (count, vh, kd), (count, vh, vd), (count, vh)],
        output_dtypes=[mx.float32] * 4,
    )  # fmt: skip

    def state(path):
        if not path:
            return S
        on = [0.0] * count
        for row in path:
            on[row] = 1.0
        block_kd = min(kd, 16)
        vd4 = vd // 4
        return _fold(
            inputs=[S, keys, deltas, decays, mx.array(on), mx.array([path[-1]], mx.uint32)],
            template=[*shape, ("BLOCK_KD", block_kd)],
            grid=(vd4, kd // block_kd, vh),
            threadgroup=(vd4, 1, 1),
            output_shapes=[(vh, kd, vd)],
            output_dtypes=[mx.float32],
        )[0]  # fmt: skip

    return gated, state


# Maximum rows solved in one call; `gated_delta_update` walks chunks of 16 rows
# in registers, keeping O(1) scratch regardless of length.
SPAN = 4096
# On M5 GPUs the fused NAX kernel runs nearly twice as fast in float16; on M4
# GPUs float32 is faster (and exact).
CHAIN_HALF = mx.float16 if matrix_accelerator() else mx.float32


_read = {
    kind: mx.fast.metal_kernel(
        name=f"qwen4_delta_read_{name}",
        input_names=["rows", "kept", "read", "conv", "dt", "decay"],
        output_names=["q", "k", "v", "beta_out", "gamma_out"],
        source=shader("delta_read.metal").replace("OUT", cast),
    )
    for kind, name, cast in (
        (mx.float32, "float", "float"),
        (mx.float16, "half", "half"),
    )
}

# By the type of the input projection's output, which the output projection
# reads in turn.
_gate = {
    kind: mx.fast.metal_kernel(
        name=f"qwen4_delta_gate_{name}",
        input_names=["rows", "out", "read", "norm"],
        output_names=["gated"],
        source=shader("delta_gate.metal").replace("HALF", cast),
    )
    for kind, name, cast in (
        (mx.float32, "float", "float"),
        (mx.bfloat16, "half", "bfloat16_t"),
    )
}


_gate_i8 = mx.fast.metal_kernel(
    name="qwen4_delta_gate_i8",
    input_names=["rows", "out", "read", "norm"],
    output_names=["q", "scale"],
    source=shader("delta_gate_i8.metal"),
)


def chain(S, kept, read, ends, conv, dt, decay, norm, dims, quantize=False):
    """A chain of any length (a prompt chunk) via MLX's fused chunked
    `gated_delta_update`: returns (gated output [R, VH * VD] in `read`'s type,
    or `(q, scale)` in 8-bit integers when `quantize=True`, and a function
    giving the state [VH, KD, VD] after any number of its rows).
    `read` is the rows' input projection, whose queries, keys and values end at
    ends[0] and whose gates at ends[1]; `kept` the filter's state."""
    kh, kd, vh, vd = dims
    count = read.shape[0]
    if count > SPAN:
        first, after = chain(
            S, kept, read[:SPAN], ends, conv, dt, decay, norm, dims
        )
        keep = kept.shape[0]
        rest, later = chain(
            after(SPAN),
            read[SPAN - keep : SPAN, : ends[0]].astype(kept.dtype),
            read[SPAN:],
            ends,
            conv,
            dt,
            decay,
            norm,
            dims,
        )
        return mx.concatenate([first, rest]), lambda rows: (
            after(rows) if rows <= SPAN else later(rows - SPAN)
        )
    # The row count is an input: as a constant every prompt length would
    # compile the kernels again.
    rows = mx.array([count], dtype=mx.uint32)
    kind = mx.float32 if read.dtype == mx.float32 else CHAIN_HALF
    shape = [("KH", kh), ("KD", kd), ("VH", vh), ("VD", vd)]
    q, k, v, b_in, g_in = _read[kind](
        inputs=[rows, kept, read, conv, dt, decay],
        template=[
            *shape, ("TAPS", conv.shape[1]), ("KEEP", kept.shape[0]),
            ("WIDTH", read.shape[1]), ("B_OFF", ends[1]),
        ],
        grid=(ends[0], count, 1),
        threadgroup=(kd, 1, 1),
        output_shapes=[
            (1, count, kh, kd),
            (1, count, kh, kd),
            (1, count, vh, vd),
            (1, count, vh),
            (1, count, vh),
        ],
        output_dtypes=[kind, kind, kind, kind, kind],
    )  # fmt: skip
    s_in = S.transpose(0, 2, 1)[None]
    out, final_state = mx.fast.gated_delta_update(q, k, v, g_in, b_in, s_in)
    if quantize and vd % 32 == 0 and vh % 4 == 0:
        padded = -(-count // int8.BM) * int8.BM
        threads = min(vh, 4) * vd
        gated = _gate_i8(
            inputs=[rows, out, read, norm],
            template=[*shape, ("WIDTH", read.shape[1]), ("Z", ends[0]), ("THREADS", threads)],
            grid=(threads, padded, 1),
            threadgroup=(threads, 1, 1),
            output_shapes=[(padded, vh * vd), (padded,)],
            output_dtypes=[mx.int8, mx.float32],
        )
    else:
        gated = _gate[read.dtype](
            inputs=[rows, out, read, norm],
            template=[*shape, ("WIDTH", read.shape[1]), ("Z", ends[0])],
            grid=(vh * vd, count, 1),
            threadgroup=(vd, 1, 1),
            output_shapes=[(count, vh * vd)],
            output_dtypes=[read.dtype],
        )[0]

    def state(rows):
        """The state after the chain's first `rows` rows."""
        if rows == count:
            return final_state[0].transpose(0, 2, 1).astype(mx.float32)
        _, partial = mx.fast.gated_delta_update(
            q[:, :rows], k[:, :rows], v[:, :rows], g_in[:, :rows], b_in[:, :rows], s_in
        )
        return partial[0].transpose(0, 2, 1).astype(mx.float32)

    return gated, state


MATRIX_ROWS = 16  # From more rows the products with the state run as matrices.
MAX_ROWS = 64  # The rule keeps a few floats per row on each thread's stack.


def rows(S, history, back, conv, z, beta, cum, within, norm, dims, ends):
    """(gated output [R, VH * VD], unit keys [KH, R, KD], delta [VH, R, VD],
    the state after each of the last `ends` rows [ends, VH, KD, VD])."""
    kh, kd, vh, vd = dims
    count = z.shape[0]
    taps = conv.shape[1]
    shape = [("KH", kh), ("KD", kd), ("VH", vh), ("VD", vd), ("R", count)]
    qkv = _prepare(
        inputs=[history, back, conv],
        template=[*shape, ("TAPS", taps)],
        grid=(2 * kh * kd + vh * vd, count, 1),
        threadgroup=(kd, 1, 1),
        output_shapes=[(count, 2 * kh * kd + vh * vd)],
        output_dtypes=[mx.float32],
    )[0]
    q = qkv[:, : kh * kd].reshape(count, kh, kd).transpose(1, 0, 2)
    k = qkv[:, kh * kd : 2 * kh * kd].reshape(count, kh, kd).transpose(1, 0, 2)
    if ends == 1 and count > MATRIX_ROWS:
        # Many rows: S' k and S' q are products of matrices (MLX tiles them),
        # the rule only walks the rows, and the state after the last row is
        # one more product.
        share = vh // kh
        sk = mx.repeat(k, share, axis=0) @ S
        sq = mx.repeat(q, share, axis=0) @ S
        delta, out = _walk(
            inputs=[
                sk,
                sq,
                qkv[:, 2 * kh * kd :],
                beta,
                cum,
                k @ k.transpose(0, 2, 1),
                q @ k.transpose(0, 2, 1),
                within,
            ],
            template=shape,
            grid=(vd, vh, 1),
            threadgroup=(32, 1, 1),
            output_shapes=[(vh, count, vd), (count, vh, vd)],
            output_dtypes=[mx.float32, mx.float32],
        )
        decay = cum.T  # [heads, R]
        scale = mx.exp(decay[:, -1:] - decay)[:, :, None]
        states = (
            mx.exp(decay[:, -1])[:, None, None] * S
            + (mx.repeat(k, share, axis=0) * scale).transpose(0, 2, 1) @ delta
        )[None]
    else:
        delta, out, states = _rule(
            inputs=[
                S,
                qkv,
                beta,
                cum,
                k @ k.transpose(0, 2, 1),
                q @ k.transpose(0, 2, 1),
                within,
            ],
            template=[*shape, ("ENDS", ends)],
            grid=(vd, vh, 1),
            threadgroup=(32, 1, 1),
            output_shapes=[(vh, count, vd), (count, vh, vd), (ends, vh, kd, vd)],
            output_dtypes=[mx.float32, mx.float32, mx.float32],
        )
    gated = _out(
        inputs=[out, z, norm],
        template=[("VH", vh), ("VD", vd)],
        grid=(vh * vd, count, 1),
        threadgroup=(vd, 1, 1),
        output_shapes=[(count, vh * vd)],
        output_dtypes=[mx.float32],
    )[0]
    return gated, k, delta, states
