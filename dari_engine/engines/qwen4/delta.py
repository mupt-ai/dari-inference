"""A Gated DeltaNet layer between its two matrix reads, in three launches.

The rows of a forward are a chain or a tree; the rule reads the committed
state once and walks the rows in order (see metal/delta_rule.metal).
"""

import mlx.core as mx

from .experts import shader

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
    gated, keys, deltas, decays = _few(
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
        return _fold(
            inputs=[S, keys, deltas, decays, mx.array(on), mx.array([path[-1]], mx.uint32)],
            template=shape,
            grid=(vd, kd, vh),
            threadgroup=(32, 1, 1),
            output_shapes=[(vh, kd, vd)],
            output_dtypes=[mx.float32],
        )[0]  # fmt: skip

    return gated, state


_weights = mx.fast.metal_kernel(
    name="qwen4_delta_weights",
    input_names=["rows", "beta", "cum", "gram"],
    output_names=["below", "onto"],
    source=shader("delta_weights.metal"),
)

_inverse = mx.fast.metal_kernel(
    name="qwen4_delta_inverse",
    input_names=["rows", "below"],
    output_names=["inverse"],
    source=shader("delta_inverse.metal"),
)

BLOCK = 64  # Rows of a chain solved by one inverse.
# Rows of a chain solved together. The products between rows grow with the
# square of their count: past this a chain is solved in spans, each starting
# from the state the one before it left (on an M5 Pro a 1,024-row chunk took
# 212 ms of DeltaNet whole and 2 x 95 in two spans).
SPAN = 512
HALF = mx.float16


_read = mx.fast.metal_kernel(
    name="qwen4_delta_read",
    input_names=["rows", "kept", "read", "conv"],
    output_names=["qk", "v"],
    source=shader("delta_read.metal"),
)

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


def chain(S, kept, read, ends, conv, beta, cum, norm, dims):
    """A chain of any length (a prompt chunk) as matrix products: (gated
    output [R, VH * VD] in `read`'s type, a function giving the state [VH,
    KD, VD] after any number of its rows). `read` is the rows' input projection, whose queries, keys and
    values end at ends[0] and whose gates at ends[1]; `kept` the filter's
    state.

    Row i's delta is beta_i (v_i - S_i' k_i), and S_i is the state decayed
    plus the deltas before i, so the deltas solve a triangular system whose
    matrix depends only on keys, betas and decays. It is solved a block of
    rows at a time: a block's inverse (metal/delta_inverse.metal) times what
    is left of its side after the blocks before it. (Joining the inverses of
    neighbouring blocks into fewer, larger ones is slower.)"""
    kh, kd, vh, vd = dims
    count, share = read.shape[0], vh // kh
    if count > SPAN:
        first, after = chain(S, kept, read[:SPAN], ends, conv, beta[:SPAN], cum[:SPAN], norm, dims)
        keep = kept.shape[0]
        rest, later = chain(
            after(SPAN),
            read[SPAN - keep : SPAN, : ends[0]].astype(kept.dtype),
            read[SPAN:],
            ends,
            conv,
            beta[SPAN:],
            cum[SPAN:] - cum[SPAN - 1 : SPAN],
            norm,
            dims,
        )
        return mx.concatenate([first, rest]), lambda rows: (
            after(rows) if rows <= SPAN else later(rows - SPAN)
        )
    # The row count is an input: as a constant every prompt length would
    # compile the kernels again.
    rows = mx.array([count], dtype=mx.uint32)
    # A chunk in half precision solves in half precision too: the products
    # between rows are most of the work, and the state stays in single.
    kind = mx.float32 if read.dtype == mx.float32 else HALF
    shape = [("KH", kh), ("KD", kd), ("VH", vh), ("VD", vd)]
    qk, v = _read(
        inputs=[rows, kept, read, conv],
        template=[
            *shape, ("TAPS", conv.shape[1]), ("KEEP", kept.shape[0]),
            ("WIDTH", read.shape[1]),
        ],
        grid=(ends[0], count, 1),
        threadgroup=(kd, 1, 1),
        output_shapes=[(kh, 2 * count, kd), (vh, count, vd)],
        output_dtypes=[kind, kind],
    )  # fmt: skip
    k = qk[:, :count]
    below, onto = _weights(
        inputs=[rows, beta, cum, qk @ k.transpose(0, 2, 1)],
        template=shape,
        grid=(count, count, vh),
        threadgroup=(32, 1, 1),
        output_shapes=[(vh, count, count), (vh, count, count)],
        output_dtypes=[kind, kind],
    )
    inverse = _inverse(
        inputs=[rows, below],
        template=[("B", BLOCK)],
        grid=(BLOCK, -(-count // BLOCK), vh),
        threadgroup=(32, 1, 1),
        output_shapes=[(vh, count, BLOCK)],
        output_dtypes=[kind],
    )[0]
    decay = cum.T[:, :, None]  # [heads, R, 1]
    from_state = mx.exp(decay).astype(kind)
    # The keys' and the queries' products with the state, for every head.
    state4 = S.reshape(kh, share, kd, vd).astype(kind)
    both = (qk[:, None] @ state4).reshape(vh, 2 * count, vd)
    side = beta.T[:, :, None].astype(kind) * (v - from_state * both[:, :count])
    deltas = []
    for a in range(0, count, BLOCK):
        b = min(a + BLOCK, count)
        left = side[:, a:b]
        if a:
            left = left - below[:, a:b, :a] @ mx.concatenate(deltas, axis=1)
        deltas.append(inverse[:, a:b, : b - a] @ left)
    delta = mx.concatenate(deltas, axis=1)
    out = from_state * both[:, count:] + onto @ delta
    gated = _gate[read.dtype](
        inputs=[rows, out, read, norm],
        template=[*shape, ("WIDTH", read.shape[1]), ("Z", ends[0])],
        grid=(vh * vd, count, 1),
        threadgroup=(vd, 1, 1),
        output_shapes=[(count, vh * vd)],
        output_dtypes=[read.dtype],
    )[0]
    keys = mx.repeat(k, share, axis=0).astype(mx.float32)

    def state(rows):
        """The state after the chain's first `rows` rows."""
        last = decay[:, rows - 1 : rows]
        carried = keys[:, :rows] * mx.exp(last - decay[:, :rows])
        change = carried.transpose(0, 2, 1) @ delta[:, :rows].astype(mx.float32)
        return mx.exp(last) * S + change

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
