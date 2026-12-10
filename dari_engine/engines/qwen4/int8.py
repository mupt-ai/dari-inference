"""Dense products of a prompt chunk in 8-bit integers, for M5 GPUs.

Their neural accelerators multiply 8-bit integers about twice as fast as
bfloat16, and a 4- or 8-bit affine matrix in groups of 64 takes them only
with a scale folded in every 64 inputs, which costs more than it saves. So
each matrix gets a copy in 8-bit integers with one scale a row, and each row
of the chunk is rounded to 8-bit integers with one scale of its own: the
product is then a plain integer product scaled once at the end.
"""

import mlx.core as mx

from .experts import shader
from .weights import Packed, join

HEADER = (
    "#include <MetalPerformancePrimitives/MetalPerformancePrimitives.h>\n"
    "#include <metal_tensor>\n"
)
BM, BN, BN_MAX, SG = 64, 64, 128, 4  # Output tile and simdgroups a threadgroup.
THREADS = 256  # Threads rounding one row.

_round = mx.fast.metal_kernel(
    name="qwen4_int8_round",
    input_names=["x", "rows"],
    output_names=["q", "scale"],
    source=shader("int8_round.metal"),
)
_product = mx.fast.metal_kernel(
    name="qwen4_int8_product",
    input_names=["q", "scale", "w", "w_scale", "rows"],
    output_names=["out"],
    header=HEADER,
    source=shader("int8_product.metal"),
)


def copy(w):
    """The matrix of a Packed `w` in 8-bit integers with a scale a row, its
    rows padded with zeros to a whole number of tiles; made once."""
    if getattr(w, "int8", None) is None:
        full = mx.dequantize(w.weight, w.scales, w.biases, w.group, w.bits)
        full = full.astype(mx.float32)
        scale = mx.maximum(mx.abs(full).max(axis=1), 1e-12) / 127
        q = mx.round(full / scale[:, None]).astype(mx.int8)
        pad = -q.shape[0] % BN_MAX
        if pad:
            q = mx.pad(q, [(0, pad), (0, 0)])
            scale = mx.pad(scale, [(0, pad)])
        mx.eval(q, scale)
        w.int8 = (q, scale)
    return w.int8


def prepare(parts):
    """Make the copies when the model loads, not in its first prompt's time.
    Only these matrices are read in integers: the output heads, whose chunk
    logits are mostly thrown away, are not among them."""
    if isinstance(parts, Packed):
        if wanted(parts):
            copy(parts)
    elif isinstance(parts, (list, tuple)):
        for part in parts:
            prepare(part)
    elif isinstance(parts, dict):
        if "inject" in parts and isinstance(parts.get("down"), Packed):
            w = parts["inject"]
            full = (
                mx.dequantize(w.weight, w.scales, w.biases, w.group, w.bits)
                if isinstance(w, Packed)
                else w
            )
            parts["inject_f16"] = full.astype(mx.float16)
            mx.eval(parts["inject_f16"])
        for name, part in parts.items():
            if name != "both":
                prepare(part)


def wanted(w):
    """Whether a chunk reads `w` in integers. Mixes' 8,192-input down matrices
    are included because mix_write/mix_norm already quantize the streams as
    they normalize them; tiny 4-row inject matrices are fused there instead."""
    return (
        w.weight.ndim == 2
        and w.shape[0] >= 64
        and w.shape[1] <= 8192
        and w.shape[1] % 32 == 0
    )


def product_quantized(q, scale, w, rows, dtype):
    """x @ w' for a prompt chunk whose rows are already rounded and padded to
    a multiple of BM in `(q, scale)`."""
    n = w.shape[0]
    k = q.shape[1]
    q_w, scale_w = copy(w)
    padded = q.shape[0]
    bn = BN_MAX if (n >= 2048 or k >= 4096) else BN
    count = mx.array([rows], dtype=mx.uint32)
    return _product(
        inputs=[q, scale, q_w, scale_w, count],
        template=[("K", k), ("N", n), ("BM", BM), ("BN", bn), ("SG", SG), ("T", dtype)],
        grid=(32 * SG * (q_w.shape[0] // bn), padded // BM, 1),
        threadgroup=(32 * SG, 1, 1),
        output_shapes=[(rows, n)],
        output_dtypes=[dtype],
    )[0]


def product(x, w, dtype):
    """x @ w' for the rows of a prompt chunk, in `dtype`."""
    rows, k = x.shape
    padded = -(-rows // BM) * BM
    count = mx.array([rows], dtype=mx.uint32)
    q, scale = _round(
        inputs=[x, count],
        template=[("K", k), ("THREADS", THREADS)],
        grid=(THREADS, padded, 1),
        threadgroup=(THREADS, 1, 1),
        output_shapes=[(padded, k), (padded,)],
        output_dtypes=[mx.int8, mx.float32],
    )
    return product_quantized(q, scale, w, rows, dtype)
