"""Reading one vector from the four residual streams, in two launches.

The read is a gate through a low-rank bottleneck over the normalized streams
(about twenty MLX operations, 81 times a forward); here the norm, both small
matrices, the gate and the mean are fused around the two matrix reads.
"""

import mlx.core as mx

from . import int8, weights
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


_down_tiled = mx.fast.metal_kernel(
    name="qwen4_mix_down_tiled",
    input_names=["n", "w", "scales", "biases"],
    output_names=["bottleneck", "inject"],
    source=shader("mix_down_tiled.metal"),
)

_up_tiled = mx.fast.metal_kernel(
    name="qwen4_mix_up_tiled",
    input_names=["bottleneck", "n", "w", "scales", "biases"],
    output_names=["mixed"],
    source=shader("mix_up_tiled.metal"),
)

_norm_f32 = mx.fast.metal_kernel(
    name="qwen4_mix_norm_float",
    input_names=["h", "norm"],
    output_names=["n"],
    source=shader("mix_norm_f32.metal"),
)

_write_f32 = mx.fast.metal_kernel(
    name="qwen4_mix_write_float",
    input_names=["h", "x", "inject", "norm"],
    output_names=["out", "n"],
    source=shader("mix_write_f32.metal"),
)

_norm = mx.fast.metal_kernel(
    name="qwen4_mix_norm",
    input_names=["h", "norm", "inject_w"],
    output_names=["n", "next_inject"],
    source=shader("mix_norm.metal"),
)

_norm_i8 = mx.fast.metal_kernel(
    name="qwen4_mix_norm_i8",
    input_names=["h", "norm", "inject_w", "rows"],
    output_names=["nq", "nscale", "next_inject"],
    source=shader("mix_norm_i8.metal"),
)

_blend = mx.fast.metal_kernel(
    name="qwen4_mix_blend",
    input_names=["gate", "n"],
    output_names=["mixed"],
    source=shader("mix_blend.metal"),
)

_up_blend = mx.fast.metal_kernel(
    name="qwen4_mix_up_blend",
    input_names=["low_q", "low_s", "up_w", "up_ws", "nq", "nscale", "rows"],
    output_names=["mixed"],
    header=int8.HEADER,
    source=shader("mix_up_blend.metal"),
)

_write = mx.fast.metal_kernel(
    name="qwen4_mix_write",
    input_names=["h", "x", "inject", "norm", "inject_w"],
    output_names=["out", "n", "next_inject"],
    source=shader("mix_write.metal"),
)

_write_i8 = mx.fast.metal_kernel(
    name="qwen4_mix_write_i8",
    input_names=["h", "x", "inject", "norm", "inject_w", "rows"],
    output_names=["out", "nq", "nscale", "next_inject"],
    source=shader("mix_write_i8.metal"),
)

_squash_round = mx.fast.metal_kernel(
    name="qwen4_mix_squash_round",
    input_names=["low", "rows"],
    output_names=["q", "scale", "inject"],
    source=shader("mix_squash_round.metal"),
)

GROUP = 256  # Threads of a threadgroup summing one stream's squares in f32 decode.
SPLIT_DOWN = 8  # Simdgroups splitting K of down+inject in mix_down_tiled.
SG_UP = 2  # Simdgroups per threadgroup in mix_up_tiled.
_UP_BM, _UP_BN, _UP_SG = 32, 64, 2


def fits_wide(r, hidden):
    packed = all(isinstance(r[k], Packed) for k in ("down", "up"))
    return packed and hidden % 128 == 0 and r["norm"].size % 4 == 0


def _uses_int8(r):
    return (
        weights.INT8
        and getattr(r["down"], "int8", None) is not None
        and getattr(r["up"], "int8", None) is not None
        and r["down"].shape[0] % 128 == 0
    )


def _inject_weight(r):
    if "inject_f16" not in r:
        w = r["inject"]
        full = (
            mx.dequantize(w.weight, w.scales, w.biases, w.group, w.bits)
            if isinstance(w, Packed)
            else w
        )
        r["inject_f16"] = full.astype(mx.float16)
        mx.eval(r["inject_f16"])
    return r["inject_f16"]


def _tps(hidden):
    return min(hidden // 4, 128)


def fits_tiled(r, hidden):
    """Whether the fused 2..16-row tiled mix kernels fit `r`."""
    keys = ("down", "up", "inject") if "inject" in r else ("down", "up")
    threads = min(hidden // 4, GROUP)
    return (
        all(getattr(r[k], "bits", 0) == 8 and r[k].group == 64 for k in keys)
        and hidden % 4 == 0
        and threads > 0
        and (hidden // 4) % threads == 0
        and hidden % (8 * SG_UP) == 0
        and r["down"].shape[0] % 64 == 0
    )


def written(h, x, inject, r, hidden, dtype=WIDE_DTYPE):
    """(the streams after a layer wrote x into each by its own amount, the
    same normalized in `dtype` for the read `r` that follows)."""
    rows, width = h.shape
    streams = width // hidden
    if dtype == mx.float32:
        threads = min(hidden // 4, GROUP)
        per = hidden // threads
        x_bf16 = x.dtype == mx.bfloat16
        if not x_bf16 and x.dtype != mx.float32:
            x = x.astype(mx.float32)
        do_norm = r is not None
        norm = r["norm"] if do_norm else h
        out, n = _write_f32(
            inputs=[h, x, inject, norm],
            template=[
                ("H", hidden), ("STREAMS", streams), ("PER", per),
                ("NORM", norm.size), ("X_BF16", int(x_bf16)),
                ("DO_NORM", int(do_norm)),
            ],
            grid=(threads * streams, rows, 1),
            threadgroup=(threads, 1, 1),
            output_shapes=[(rows, width), (rows, width) if do_norm else (1,)],
            output_dtypes=[mx.float32, mx.float32],
        )  # fmt: skip
        return out, n if do_norm else None
    tps = _tps(hidden)
    x_bf16 = x.dtype == mx.bfloat16
    if not x_bf16 and x.dtype != mx.float32:
        x = x.astype(mx.float32)
    shape = [
        ("H", hidden),
        ("STREAMS", streams),
        ("NORM", r["norm"].size),
        ("TPS", tps),
        ("X_BF16", int(x_bf16)),
    ]
    has_inject = "inject" in r
    inject_w = _inject_weight(r) if has_inject else mx.zeros((1,), dtype=mx.float16)
    if _uses_int8(r):
        padded = -(-rows // int8.BM) * int8.BM
        count = mx.array([rows], dtype=mx.uint32)
        out, nq, nscale, next_inject = _write_i8(
            inputs=[h, x, inject, r["norm"], inject_w, count],
            template=[*shape, ("HAS_INJECT", int(has_inject))],
            grid=(tps * streams, padded, 1),
            threadgroup=(tps * streams, 1, 1),
            output_shapes=[
                (rows, width),
                (padded, width),
                (padded,),
                (rows if has_inject else 1, streams),
            ],
            output_dtypes=[mx.float32, mx.int8, mx.float32, mx.float32],
        )
        return out, (nq, nscale, next_inject if has_inject else None)
    out, n_half, next_inject = _write(
        inputs=[h, x, inject, r["norm"], inject_w],
        template=[*shape, ("HAS_INJECT", int(has_inject))],
        grid=(tps * streams, rows, 1),
        threadgroup=(tps * streams, 1, 1),
        output_shapes=[
            (rows, width),
            (rows, width),
            (rows if has_inject else 1, streams),
        ],
        output_dtypes=[mx.float32, WIDE_DTYPE, mx.float32],
    )
    return out, (n_half, next_inject if has_inject else None)


def tiled_mix(r, h, hidden, n=None, out_dtype=mx.float32):
    """(mixed [rows, hidden], inject [rows, streams] or None) for 2..16 rows
    in two launches (plus norm when `n` was not precomputed by `written`)."""
    rows, width = h.shape
    streams = width // hidden
    if n is None:
        threads = min(hidden // 4, GROUP)
        per = hidden // threads
        n = _norm_f32(
            inputs=[h, r["norm"]],
            template=[
                ("H", hidden), ("STREAMS", streams), ("PER", per),
                ("NORM", r["norm"].size),
            ],
            grid=(threads * streams, rows, 1),
            threadgroup=(threads, 1, 1),
            output_shapes=[(rows, width)],
            output_dtypes=[mx.float32],
        )[0]  # fmt: skip
    down, up = r["down"], r["up"]
    low = down.shape[0]
    has_inject = "inject" in r
    if has_inject:
        if "both" not in r:
            r["both"] = join([down, r["inject"]])[0]
        down = r["both"]
    nb = down.shape[0]
    tiles = (rows + 7) // 8
    bottleneck, take = _down_tiled(
        inputs=[n, down.weight, down.scales, down.biases],
        template=[
            ("M", rows),
            ("K", width),
            ("N", nb),
            ("LOW", low),
            ("SPLIT", SPLIT_DOWN),
        ],
        grid=(32 * SPLIT_DOWN * ((nb + 7) // 8), tiles, 1),
        threadgroup=(32 * SPLIT_DOWN, 1, 1),
        output_shapes=[(rows, low), (rows, max(nb - low, 1))],
        output_dtypes=[mx.float32, mx.float32],
    )
    mixed = _up_tiled(
        inputs=[bottleneck, n, up.weight, up.scales, up.biases],
        template=[
            ("M", rows),
            ("K", low),
            ("H", hidden),
            ("STREAMS", streams),
            ("SIMDGROUPS", SG_UP),
            ("TILES", tiles),
            ("OUT", out_dtype),
        ],
        grid=(32 * SG_UP * (hidden // (8 * SG_UP)), 1, 1),
        threadgroup=(32 * SG_UP, 1, 1),
        output_shapes=[(rows, hidden)],
        output_dtypes=[out_dtype],
    )[0]
    return mixed, take if has_inject else None


def wide(r, h, hidden, squashed, injection, n=None):
    """(mixed, inject) for the streams of a prompt chunk, in half precision
    (or 8-bit integers on M5 GPUs): each stream is passed over once on the way
    in and the gates once on the way out. `n` is the normalized streams where
    the write before left them."""
    rows, width = h.shape
    streams = width // hidden
    tps = _tps(hidden)
    down = r["down"]
    has_inject = "inject" in r
    if _uses_int8(r):
        padded = -(-rows // int8.BM) * int8.BM
        count = mx.array([rows], dtype=mx.uint32)
        if not isinstance(n, tuple):
            inject_w = _inject_weight(r) if has_inject else mx.zeros((1,), dtype=mx.float16)
            nq, nscale, next_inject = _norm_i8(
                inputs=[h, r["norm"], inject_w, count],
                template=[
                    ("H", hidden),
                    ("STREAMS", streams),
                    ("NORM", r["norm"].size),
                    ("TPS", tps),
                    ("HAS_INJECT", int(has_inject)),
                ],
                grid=(tps * streams, padded, 1),
                threadgroup=(tps * streams, 1, 1),
                output_shapes=[
                    (padded, width),
                    (padded,),
                    (rows if has_inject else 1, streams),
                ],
                output_dtypes=[mx.int8, mx.float32, mx.float32],
            )
            inject = next_inject if has_inject else None
        else:
            nq, nscale, inject = n
        low = int8.product_quantized(nq, nscale, down, rows, WIDE_DTYPE)
        d = down.shape[0]
        threads = min(d, 256)
        low_q, low_s, _ = _squash_round(
            inputs=[low, count],
            template=[
                ("D", d),
                ("W", d),
                ("STREAMS", streams),
                ("HAS_INJECT", 0),
                ("THREADS", threads),
            ],
            grid=(threads, padded, 1),
            threadgroup=(threads, 1, 1),
            output_shapes=[(padded, d), (padded,), (1, streams)],
            output_dtypes=[mx.int8, mx.float32, mx.float32],
        )
        up_w, up_ws = int8.copy(r["up"])
        mixed = _up_blend(
            inputs=[low_q, low_s, up_w, up_ws, nq, nscale, count],
            template=[
                ("K", d),
                ("H", hidden),
                ("STREAMS", streams),
                ("BM", _UP_BM),
                ("BN", _UP_BN),
                ("SG", _UP_SG),
            ],
            grid=(32 * _UP_SG * (hidden // _UP_BN), padded // _UP_BM, 1),
            threadgroup=(32 * _UP_SG, 1, 1),
            output_shapes=[(rows, hidden)],
            output_dtypes=[WIDE_DTYPE],
        )[0]
        return mixed, inject
    if isinstance(n, tuple):
        n_half, inject = n
    else:
        inject_w = _inject_weight(r) if has_inject else mx.zeros((1,), dtype=mx.float16)
        n_half, next_inject = _norm(
            inputs=[h, r["norm"], inject_w],
            template=[
                ("H", hidden),
                ("STREAMS", streams),
                ("NORM", r["norm"].size),
                ("TPS", tps),
                ("HAS_INJECT", int(has_inject)),
            ],
            grid=(tps * streams, rows, 1),
            threadgroup=(tps * streams, 1, 1),
            output_shapes=[(rows, width), (rows if has_inject else 1, streams)],
            output_dtypes=[WIDE_DTYPE, mx.float32],
        )
        inject = next_inject if has_inject else None
    low = half(n_half, down)
    gate = half(squashed(low), r["up"])
    mixed = _blend(
        inputs=[gate, n_half],
        template=[("H", hidden), ("STREAMS", streams)],
        grid=(hidden, rows, 1),
        threadgroup=(min(hidden, 256), 1, 1),
        output_shapes=[(rows, hidden)],
        output_dtypes=[WIDE_DTYPE],
    )[0]
    return mixed, inject
