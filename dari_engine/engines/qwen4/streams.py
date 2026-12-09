"""Reading one vector from the four residual streams, in two launches.

The read is a gate through a low-rank bottleneck over the normalized streams
(about twenty MLX operations, 81 times a forward); here the norm, both small
matrices, the gate and the mean are fused around the two matrix reads.
"""

import mlx.core as mx

from .experts import shader
from .weights import WIDE_DTYPE, Packed, half, join

_down = mx.fast.metal_kernel(
    name="qwen4_mix_down",
    input_names=[
        "h", "norm",
        "down", "down_scales", "down_biases",
        "inject", "inject_scales", "inject_biases",
    ],
    output_names=["bottleneck", "take", "inv"],
    source=shader("mix_down.metal"),
)  # fmt: skip

_up = mx.fast.metal_kernel(
    name="qwen4_mix_up",
    input_names=["h", "inv", "norm", "bottleneck", "up", "up_scales", "up_biases"],
    output_names=["mixed"],
    source=shader("mix_up.metal"),
)


def fits(r):
    packed = [r[k] for k in ("down", "up", "inject") if k in r]
    return len(packed) == 3 and all(
        getattr(p, "bits", 0) == 8 and p.group == 64 for p in packed
    )


def mix(r, h, hidden):
    """(mixed [rows, hidden], take [rows, streams]) for streams h [rows, streams * hidden]."""
    rows, width = h.shape
    streams = width // hidden
    down, up, inject = r["down"], r["up"], r["inject"]
    low = down.shape[0]
    bottleneck, take, inv = _down(
        inputs=[
            h, r["norm"],
            down.weight, down.scales, down.biases,
            inject.weight, inject.scales, inject.biases,
        ],
        template=[("K", width), ("D", low), ("STREAMS", streams), ("ROWS", rows)],
        grid=(32 * (low + streams), 1, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(rows, low), (rows, streams), (rows, streams)],
        output_dtypes=[mx.float32, mx.float32, mx.float32],
    )  # fmt: skip
    mixed = _up(
        inputs=[h, inv, r["norm"], bottleneck, up.weight, up.scales, up.biases],
        template=[("H", hidden), ("D", low), ("STREAMS", streams), ("ROWS", rows)],
        grid=(32 * hidden, 1, 1),
        threadgroup=(256, 1, 1),
        output_shapes=[(rows, hidden)],
        output_dtypes=[mx.float32],
    )[0]
    return mixed, take


_norm = mx.fast.metal_kernel(
    name="qwen4_mix_norm",
    input_names=["h", "norm"],
    output_names=["n"],
    source=shader("mix_norm.metal"),
)

_blend = mx.fast.metal_kernel(
    name="qwen4_mix_blend",
    input_names=["gate", "n"],
    output_names=["mixed"],
    source=shader("mix_blend.metal"),
)

_write = mx.fast.metal_kernel(
    name="qwen4_mix_write",
    input_names=["h", "x", "inject", "norm"],
    output_names=["out", "n"],
    source=shader("mix_write.metal"),
)

GROUP = 1024  # Threads of a threadgroup, which sums one stream's squares.


def fits_wide(r, hidden):
    packed = all(isinstance(r[k], Packed) for k in ("down", "up"))
    return packed and hidden % min(hidden, GROUP) == 0


def written(h, x, inject, r, hidden):
    """(the streams after a layer wrote x into each by its own amount, the
    same normalized for the read `r` that follows) for a prompt chunk."""
    rows, width = h.shape
    per = hidden // min(hidden, GROUP)
    return _write(
        inputs=[h, x, inject, r["norm"]],
        template=[
            ("H", hidden), ("STREAMS", width // hidden), ("PER", per),
            ("NORM", r["norm"].size),
        ],
        grid=(width // per, rows, 1),
        threadgroup=(hidden // per, 1, 1),
        output_shapes=[(rows, width), (rows, width)],
        output_dtypes=[mx.float32, WIDE_DTYPE],
    )  # fmt: skip


def wide(r, h, hidden, squashed, n=None):
    """(mixed, bottleneck outputs past the gate's) for the streams of a
    prompt chunk, in half precision as the products that read them take it
    anyway: each stream is passed over once on the way in and the gates once
    on the way out. `n` is the normalized streams where the write before
    left them."""
    rows, width = h.shape
    per = hidden // min(hidden, GROUP)
    shape = [("H", hidden), ("STREAMS", width // hidden)]
    if n is None:
        n = _norm(
            inputs=[h, r["norm"]],
            template=[*shape, ("PER", per), ("NORM", r["norm"].size)],
            grid=(width // per, rows, 1),
            threadgroup=(hidden // per, 1, 1),
            output_shapes=[(rows, width)],
            output_dtypes=[WIDE_DTYPE],
        )[0]
    down = r["down"]
    if "inject" in r:
        # One read of the streams for the bottleneck and the amounts written.
        if "both" not in r:
            r["both"] = join([down, r["inject"]])[0]
        down = r["both"]
    low = half(n, down)
    gate = half(squashed(low[:, : r["down"].shape[0]]), r["up"])
    mixed = _blend(
        inputs=[gate, n],
        template=shape,
        grid=(hidden, rows, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(rows, hidden)],
        output_dtypes=[WIDE_DTYPE],
    )[0]
    return mixed, low[:, r["down"].shape[0] :].astype(mx.float32)
