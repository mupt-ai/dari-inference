"""Checkpoints as one dict of tensors under the publisher's names, whichever
layout they were stored in: the publisher's float safetensors, or an MLX
repository with affine-quantized matrices.

The n-gram table is 20B parameters of which a token reads 16 rows, so it is
never loaded: `Table` reads rows from the files.
"""

import fcntl
import json
import os
import re
import struct
import time
from importlib.resources import files
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mlx.core as mx
import numpy as np

from ..inkling.affine_rows import affine_rows
from ..inkling.matrix_device import matrix_accelerator


class Packed:
    """An affine-quantized matrix, or a stack of them (MLX layout)."""

    def __init__(self, weight, scales, biases, bits, group):
        self.weight, self.scales, self.biases = weight, scales, biases
        self.bits, self.group = bits, group

    def __getitem__(self, i):
        return Packed(
            self.weight[i], self.scales[i], self.biases[i], self.bits, self.group
        )

    @property
    def shape(self):
        return (*self.weight.shape[:-1], self.weight.shape[-1] * 32 // self.bits)

    def rows(self, ids):
        picked = self[ids]
        return mx.dequantize(
            picked.weight, picked.scales, picked.biases, self.group, self.bits
        ).astype(mx.float32)


# New tokens read together (17 rows or more) run in half precision where that saves
# passes over memory: its dense products, the stream reads between them
# (streams.wide) and the DeltaNet gates in bfloat16, and on M5 GPUs, whose
# neural accelerators only run half-precision products, the experts through
# MLX's sorted bfloat16 gather. Decode is not touched.
# An M5 Pro reads a 4K prompt at 1,640 tokens a second instead of 680 and an
# M4 Pro at 590 instead of 490. The logits part ways with full precision's
# (as they do for any small perturbation: routing is discontinuous), but the
# text is predicted as well: over 18,944 positions of code and prose the
# clipped negative log likelihood of the true next token moved by -0.1% +-
# 0.2% on an M4 Pro, and by -0.1% +- 0.2% over 16,384 positions of source on
# an M5 Pro. QWEN4_PREFILL_FAST=0 turns it off.
FAST = os.environ.get("QWEN4_PREFILL_FAST", "1") != "0"
WIDE = 17 if FAST else 1 << 30  # Rows from which products run in WIDE_DTYPE.
WIDE_DTYPE = mx.bfloat16
# On M5 GPUs the dense products of a prompt chunk run in 8-bit integers:
# QWEN4_INT8=0 turns it off.
INT8 = FAST and matrix_accelerator() and os.environ.get("QWEN4_INT8", "1") != "0"
# On M5 GPUs, few-row decode dense projections (2..16 rows, N >= 1024) run in
# bfloat16 via MLX's Apple10 NAX quantized_matmul (+0.05% NLL vs float32 over
# 1,024 code+prose positions, 0.989 top1 agreement): QWEN4_DECODE_HALF=0 turns it off.
DECODE_HALF = (
    FAST and matrix_accelerator() and os.environ.get("QWEN4_DECODE_HALF", "1") != "0"
)


_few = mx.fast.metal_kernel(
    name="qwen4_affine_few",
    input_names=["x", "w", "scales", "biases"],
    output_names=["out"],
    source=files(__package__).joinpath("metal", "affine_few.metal").read_text("utf-8"),
)
_tiled = mx.fast.metal_kernel(
    name="qwen4_affine_tiled",
    input_names=["a", "w", "scales", "biases"],
    output_names=["out"],
    source=files(__package__).joinpath("metal", "affine_tiled.metal").read_text("utf-8"),
)
CH = 2  # Output channels a simdgroup owns.


def few(x, w):
    """x @ w' for two to four rows, reading the packed matrix once."""
    rows, k = x.shape
    n = w.shape[0]
    return _few(
        inputs=[x, w.weight, w.scales, w.biases],
        template=[("R", rows), ("K", k), ("N", n), ("BITS", w.bits), ("CH", CH)],
        grid=(32 * -(-n // CH), 1, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(rows, n)],
        output_dtypes=[mx.float32],
    )[0]


def half_qmm(x, w):
    """x @ w' in WIDE_DTYPE via MLX's quantized_matmul (Apple10 NAX on M5),
    caching converted scales/biases on `w` without calling mx.eval (safe inside
    mx.compile and worker threads)."""
    sb = getattr(w, "_half_sb", None)
    if sb is None:
        sb = (w.scales.astype(WIDE_DTYPE), w.biases.astype(WIDE_DTYPE))
        w._half_sb = sb
    scales, biases = sb
    return mx.quantized_matmul(
        x if x.dtype == WIDE_DTYPE else x.astype(WIDE_DTYPE),
        w.weight,
        scales,
        biases,
        True,
        w.group,
        w.bits,
    )


def half(x, w):
    """x @ w' for a prompt chunk and a packed matrix, in half precision:
    MLX's tiled product (on M5 GPUs the neural accelerators run it several
    times faster than float32), or there the 8-bit integer one for the
    matrices the model gave a copy when it loaded (see int8.prepare).
    Scales and biases in the same type: float32 ones would promote the
    product back to float32."""
    if INT8 and getattr(w, "int8", None) is not None:
        from . import int8

        return int8.product(x, w, WIDE_DTYPE)
    return half_qmm(x, w)


def chunk(x, w):
    """lin(x, w) for a prompt chunk, left in the type the product ran in."""
    wide = isinstance(w, Packed) and w.weight.ndim == 2 and x.shape[0] >= WIDE
    return half(x, w) if wide else lin(x, w)


def tiled(x, w):
    """x @ w' for a few rows through 8x8 or 8x16 matrix tiles, reading the
    packed matrix once for up to 16 rows."""
    m, k = x.shape
    n = w.shape[0]
    if 1 <= m <= 16 and w.group == 64 and w.bits in (4, 8) and k % (512 // w.bits) == 0:
        tiles = 1 if m <= 8 else 2
        ch = 2
        split = 2
        return _tiled(
            inputs=[x.astype(mx.float32), w.weight, w.scales, w.biases],
            template=[
                ("M", m),
                ("K", k),
                ("N", n),
                ("BITS", w.bits),
                ("SPLIT", split),
                ("CH", ch),
                ("TILES", tiles),
            ],
            grid=(32 * split * -(-n // (8 * ch)), 1, 1),
            threadgroup=(32 * split, 1, 1),
            output_shapes=[(m, n)],
            output_dtypes=[mx.float32],
        )[0]
    return affine_rows(x, w.weight, w.scales, w.biases, w.bits, mx.float32)


def narrow(head, step=1 << 14):
    """A packed vocabulary head on a 4-bit grid, some rows at a time: all of
    it in float32 at once would be two gigabytes."""
    parts = []
    for at in range(0, head.shape[0], step):
        rows = head[slice(at, at + step)]
        full = mx.dequantize(rows.weight, rows.scales, rows.biases, rows.group, rows.bits)
        part = mx.quantize(full, group_size=64, bits=4)
        mx.eval(part)
        parts.append(part)
    weight, scales, biases = (mx.concatenate(field) for field in zip(*parts))
    scales, biases = scales.astype(mx.float32), biases.astype(mx.float32)
    mx.eval(weight, scales, biases)
    return Packed(weight, scales, biases, 4, 64)


def lin(x, w):
    """x @ w' for a float or a packed matrix, or a stack of them."""
    if not isinstance(w, Packed):
        return x @ mx.swapaxes(w, -1, -2)
    if x.ndim == 2 and w.weight.ndim == 2 and x.shape[0] >= WIDE:
        return half(x, w).astype(mx.float32)
    # MLX reads the weights once per row for one row. On M5 GPUs MLX's bfloat16
    # quantized_matmul hits Apple10 NAX for 2..16 rows without the R=8->9 cliff.
    # On M4, `few` reads weights once for two or three rows and `tiled` for 4..16.
    packed = x.ndim == 2 and w.weight.ndim == 2 and w.group == 64 and w.bits in (4, 8)
    if DECODE_HALF and packed and 2 <= x.shape[0] < WIDE and w.shape[0] >= 1024:
        return half_qmm(x, w).astype(mx.float32)
    if packed and 2 <= x.shape[0] <= 3 and w.shape[0] >= 2048 and x.shape[1] % 256 == 0:
        return few(x, w)
    if packed and 4 <= x.shape[0] <= 24 and w.shape[0] >= 1024:
        return tiled(x, w)
    return mx.quantized_matmul(x, w.weight, w.scales, w.biases, True, w.group, w.bits)


def lin_decode(x, w):
    """Like `lin`, leaving the output in WIDE_DTYPE when M5 NAX `half_qmm` ran
    so callers that consume bfloat16 directly (e.g. mix_write_f32) skip the cast."""
    if (
        DECODE_HALF
        and isinstance(w, Packed)
        and x.ndim == 2
        and w.weight.ndim == 2
        and w.group == 64
        and w.bits in (4, 8)
        and 2 <= x.shape[0] < WIDE
        and w.shape[0] >= 1024
    ):
        return half_qmm(x, w)
    return lin(x, w)


def widen(packed):
    """The same matrix with each value in a byte: the row tiles read 4- or
    8-bit fields, and a byte holds any narrower grid exactly."""
    bits = packed.bits
    words = np.array(packed.weight)
    span = np.lcm(bits, 32)  # Bits after which the fields realign with words.
    words = words.reshape(*words.shape[:-1], -1, span // 32).astype(np.uint64)
    values = []
    for field in range(span // bits):
        word, offset = divmod(field * bits, 32)
        value = words[..., word] >> np.uint64(offset)
        if offset + bits > 32:
            value |= words[..., word + 1] << np.uint64(32 - offset)
        values.append((value & np.uint64((1 << bits) - 1)).astype(np.uint8))
    stacked = np.stack(values, axis=-1).reshape(*packed.weight.shape[:-1], -1)
    weight = mx.array(np.ascontiguousarray(stacked).view(np.uint32))
    return Packed(weight, packed.scales, packed.biases, 8, packed.group)


def join(parts):
    """Matrices with the same input stacked into one, so one read serves them
    all; returns it and where each part's outputs end."""
    ends = np.cumsum([p.shape[0] for p in parts]).tolist()
    if not isinstance(parts[0], Packed):
        return mx.concatenate(parts), ends
    first = parts[0]
    assert all((p.bits, p.group) == (first.bits, first.group) for p in parts)
    stacked = [
        mx.concatenate([getattr(p, f) for p in parts])
        for f in ("weight", "scales", "biases")
    ]
    return Packed(*stacked, first.bits, first.group), ends


def rows(w, ids):
    """Rows of an embedding matrix."""
    return w.rows(ids) if isinstance(w, Packed) else w[ids]


class Stored:
    """A matrix inside a memory-mapped file."""

    def __init__(self, file, offset, shape, kind):
        self.file, self.offset, self.shape = file, offset, shape
        self.kind = np.dtype(kind)


# Memory to spare for the n-gram table in the file cache, beside the weights.
SPARE = mx.device_info()["memory_size"] >= 44 << 30
PAGE = 4096  # No larger than the system's pages.
PROBE = 64  # Rows read to tell whether a prompt's rows are in memory.
IN_MEMORY = 15e-6  # Seconds a row's read takes at most when it is.
AHEAD = 1 << 20  # Rows read ahead that are kept at most.
BATCH = 256  # Rows one read-ahead task fetches at most.
WORKERS = 32  # Row reads in flight: a row that is not in memory is a disk read.
READERS = ThreadPoolExecutor(WORKERS)


class Table:
    """The hashed n-gram embedding: equal shards of rows, read where they lie.
    A shard is a float array, or (weight, scales, biases) of 4-bit rows in
    mapped files. The rows a token needs are scattered over 12 GB, so most of
    them are not in memory, and one page fault at a time they cost more than
    the rest of the forward: threads read them from the disk together first
    (`expect`, ahead of time for a whole prompt). A Mac with memory to spare
    holds the whole table mapped (`warm`); another keeps the rows read ahead
    themselves, for the file cache would drop a long prompt's before use."""

    def __init__(self, shards, group=None, scale=1.0):
        self.shards, self.group, self.scale = shards, group, scale
        first = shards[0][0] if group else shards[0]
        self.per_shard = first.shape[0]
        if group:
            self.files = list({id(p.file): p.file for s in shards for p in s}.values())
            self.handles = [os.open(f.filename, os.O_RDONLY) for f in self.files]
            self.ahead = {}  # Row -> (the read under way that holds it, where).
            if not SPARE:
                for handle in self.handles:
                    # The rows read are kept here, not in the file cache.
                    fcntl.fcntl(handle, fcntl.F_NOCACHE, 1)
            number = {id(f): i for i, f in enumerate(self.files)}
            # Per field (weight, scales, biases): each shard's file and offset.
            self.fields = [
                (
                    np.array([number[id(s[f].file)] for s in shards]),
                    np.array([s[f].offset for s in shards]),
                    shards[0][f].shape[1] * shards[0][f].kind.itemsize,
                    shards[0][f].kind,
                )
                for f in range(3)
            ]
            # Per field, a zero-copy 2D numpy view into each shard's mapped bytes.
            self.views = [
                [
                    np.ndarray(
                        (self.per_shard, w // k.itemsize),
                        dtype=k,
                        buffer=s[f].file,
                        offset=s[f].offset,
                    )
                    for s in shards
                ]
                for f, (_, _, w, k) in enumerate(self.fields)
            ]

    def rows(self, ids):
        """Float rows for an integer array of row numbers, as [*ids.shape, dim]."""
        flat = np.asarray(ids).reshape(-1).astype(np.int64)
        shard, row = np.divmod(flat, self.per_shard)
        if not self.group:
            out = np.stack(
                [
                    np.asarray(self.shards[s][r], dtype=np.float32)
                    for s, r in zip(shard, row)
                ]
            )
            return mx.array(out.reshape(*np.shape(ids), -1) * self.scale)
        if not SPARE:
            weight, scales, biases = self._ahead(flat)
        else:
            if len(flat) <= FEW:
                for done in self.expect(ids):
                    done.result()
            weight, scales, biases = self._read_shards(shard, row)
        out = mx.dequantize(
            mx.array(weight),
            mx.array(scales).view(mx.bfloat16).astype(mx.float32),
            mx.array(biases).view(mx.bfloat16).astype(mx.float32),
            self.group,
            4,
        )
        if self.scale != 1.0:
            out = out * self.scale
        return out.reshape(*np.shape(ids), -1)

    def _read_shards(self, shard, row):
        """Gather each field from its per-shard 2D mapped views, grouped by shard."""
        n = len(shard)
        if n <= FEW:
            return [
                np.stack([sv[s][r] for s, r in zip(shard.tolist(), row.tolist())])
                for sv in self.views
            ]
        order = np.argsort(shard)
        s_sorted, r_sorted = shard[order], row[order]
        cuts = np.searchsorted(s_sorted, np.arange(len(self.shards) + 1))
        out_fields = []
        for f_idx, (_, _, w, k) in enumerate(self.fields):
            sv = self.views[f_idx]
            out = np.empty((n, w // k.itemsize), k)
            for s_id in range(len(self.shards)):
                a, b = cuts[s_id], cuts[s_id + 1]
                if a < b:
                    out[order[a:b]] = sv[s_id][r_sorted[a:b]]
            out_fields.append(out)
        return out_fields

    def expect(self, ids):
        """Start reading rows into memory, in the order given; returns the
        reads under way."""
        if not self.group:
            return []
        flat = np.asarray(ids).reshape(-1).astype(np.int64)
        if not SPARE:
            if len(self.ahead) > AHEAD:
                self.ahead.clear()  # Rows of prompts that were never read.
            fresh = [r for r in dict.fromkeys(flat.tolist()) if r not in self.ahead]
            # A token's few rows spread over the readers: one after another
            # they would hold up its forward.
            batch = max(1, min(BATCH, len(fresh) // WORKERS))
            for i in range(0, len(fresh), batch):
                part = fresh[i : i + batch]
                job = READERS.submit(self._fetch, part)
                self.ahead.update((r, (job, j)) for j, r in enumerate(part))
            return []
        spans = self._spans(*np.divmod(flat, self.per_shard))
        reads = [
            (self.handles[f], int(at), width)
            for i in range(len(flat))
            for file, start, width, _ in spans
            for f, at in [(file[i], start[i])]
        ]
        if len(reads) > 4 * PROBE:
            # Rows already in memory (see `warm`) need no reading, and the
            # reads of a whole prompt would hold up the threads building its
            # forwards: a few of them tell.
            start = time.perf_counter()
            self._touch(reads[:: len(reads) // PROBE])
            if time.perf_counter() - start < PROBE * IN_MEMORY:
                return []
        share = max(3 * FEW // WORKERS, -(-len(reads) // (8 * WORKERS)))
        return [
            READERS.submit(self._touch, reads[i : i + share])
            for i in range(0, len(reads), share)
        ]

    def _fetch(self, rows):
        """The fields of some rows, read from the files."""
        spans = self._spans(*np.divmod(np.array(rows), self.per_shard))
        return [
            np.frombuffer(
                b"".join(
                    os.pread(self.handles[f], width, at)
                    for f, at in zip(file.tolist(), start.tolist())
                ),
                kind,
            ).reshape(len(rows), -1)
            for file, start, width, kind in spans
        ]

    def _ahead(self, flat):
        """The fields of rows from the reads under way for them (`expect`),
        which wait for the disk only if it has not caught up."""
        rows, back = np.unique(flat, return_inverse=True)
        self.expect(rows)
        found = [self.ahead.pop(r) for r in rows.tolist()]
        return [
            np.stack([job.result()[field][at] for job, at in found])[back]
            for field in range(3)
        ]

    def warm(self):
        """Start bringing the whole table into memory, which the system takes
        back when it is short: a prompt's first chunk otherwise waits for its
        rows, a page fault each even when the file cache holds them."""
        step = 64 << 20
        for file, offset, width, _ in self.fields:
            size = self.per_shard * width
            for f, start in zip(file.tolist(), offset.tolist()):
                for at in range(start, start + size, step):
                    end = min(at + step, start + size)
                    READERS.submit(self._map, self.files[f], at, end)

    @staticmethod
    def _map(mapped, start, end):
        mapped[start:end:PAGE].sum()  # One byte of each page maps it.

    @staticmethod
    def _touch(reads):
        for handle, at, width in reads:
            os.pread(handle, width, at)

    def _spans(self, shard, row):
        """Per field: each row's file, first byte, byte count, and type."""
        return [
            (file[shard], offset[shard] + row * width, width, kind)
            for file, offset, width, kind in self.fields
        ]


FEW = 64  # Up to this many rows `rows` waits for the disk itself (decoding).


TABLE = "ple.ple_embedding.ngram_embedding."


def from_reference(tensors):
    """The publisher's layout: `model.` or `model.language_model.` prefixes,
    gate and up projections of the experts stacked in one tensor."""
    out, shards = {}, {}
    for name, value in tensors.items():
        name = re.sub(r"^model\.(language_model\.)?", "", name)
        if TABLE in name:
            layer, part = name.split(TABLE)
            index = int(re.search(r"\d+", part).group()) if "shard" in part else 0
            shards.setdefault(layer, {})[index] = value
        elif name.endswith("mlp.experts.gate_up_proj"):
            half = value.shape[1] // 2
            out[name.replace("gate_up_proj", "gate")] = value[:, :half]
            out[name.replace("gate_up_proj", "up")] = value[:, half:]
        elif name.endswith("mlp.experts.down_proj"):
            out[name.replace("down_proj", "down")] = value
        elif name.endswith("conv1d.weight"):
            out[name] = value.reshape(value.shape[0], -1)
        else:
            out[name] = value
    for layer, parts in shards.items():
        out[layer + "ple.table"] = Table([parts[i] for i in sorted(parts)])
    return out


# The DeltaNet projections are 8-bit in the repository and more than half of
# the dense bytes a token reads (0.96 of 1.7 GB). On a 4-bit grid a token
# reads 0.48 GB less (an M4 Pro decodes 8% faster) and the text is predicted
# as well: over 30,480 positions of code and prose the clipped negative log
# likelihood of the true next token moved by -0.2% +- 0.2% (reading the prompt
# in other chunks moves it by 0.1%). The shared expert's matrices likewise
# (+0.1% +- 0.2%), which lets it run as one more route of the experts'
# kernels. The attention projections cost 1.2% the same way, the output
# matrix 0.8% and the stream mixers 13%: they stay as they are.
# QWEN4_NARROW=0 keeps the repository's.
NARROW = os.environ.get("QWEN4_NARROW", "1") != "0"
NARROWED = (".linear_attn.", ".mlp.shared_expert.")


def narrowed(packed):
    """The same matrix on a 4-bit grid, in groups of 64 as the experts are."""
    full = mx.dequantize(
        packed.weight, packed.scales, packed.biases, packed.group, packed.bits
    )
    weight, scales, biases = mx.quantize(full, 64, 4)
    scales, biases = scales.astype(mx.float32), biases.astype(mx.float32)
    mx.eval(weight, scales, biases)
    return Packed(weight, scales, biases, 4, 64)


def resident(tensors):
    """Read every matrix into memory and through the GPU now. MLX otherwise
    reads each from its file when first used, and the GPU maps its pages on
    first use; a prompt only meets the experts it routes to, so the first
    requests would wait for the rest (the first 3K-token prompt took 19 s
    instead of 7). The n-gram table follows into the file cache where
    there is memory for it."""
    arrays = []
    for value in tensors.values():
        if isinstance(value, Packed):
            arrays += [value.weight, value.scales, value.biases]
        elif isinstance(value, mx.array):
            arrays.append(value)
    mx.eval(arrays, [a.sum() for a in arrays])
    for value in tensors.values():
        if isinstance(value, Table) and value.group and SPARE:
            value.warm()


def header(path):
    """A safetensors file's tensors: name -> (dtype, shape, byte offset)."""
    with open(path, "rb") as f:
        size = struct.unpack("<Q", f.read(8))[0]
        entries = json.loads(f.read(size))
    return {
        name: (e["dtype"], e["shape"], 8 + size + e["data_offsets"][0])
        for name, e in entries.items()
        if name != "__metadata__"
    }


def from_mlx(snapshot):
    """An MLX repository: returns (text config, tensors). Matrices stay
    packed; small float tensors become float32; the n-gram table stays on
    disk."""
    snapshot = Path(snapshot)
    config = json.loads((snapshot / "config.json").read_text())
    quantization = config["quantization"]
    files = sorted(snapshot.glob("model-*.safetensors"))
    where = {
        name: (path, *entry) for path in files for name, entry in header(path).items()
    }

    maps = {}  # One map per file: the table alone is hundreds of tensors.

    def stored(name):
        path, dtype, shape, offset = where[name]
        if path not in maps:
            maps[path] = np.memmap(path, np.uint8, "r")
        kind = {"U32": np.uint32, "BF16": np.uint16}[dtype]
        return Stored(maps[path], offset, shape, kind)

    out, shards, scale = {}, {}, {}
    lazy = {}
    for path in files:
        lazy.update(mx.load(str(path)))
    for name in where:
        if name.startswith("vision_tower.") or name.endswith((".scales", ".biases")):
            continue
        short = re.sub(r"^language_model\.(model\.)?", "", name)
        module = name.removesuffix(".weight")
        if TABLE in short:
            layer, part = short.split(TABLE)
            if part == "weight_scale":
                scale[layer] = float(lazy[name].astype(mx.float32).item())
            else:
                index = int(re.search(r"\d+", part).group())
                shards.setdefault(layer, {})[index] = tuple(
                    stored(f"{module}.{field}")
                    for field in ("weight", "scales", "biases")
                )
            continue
        short = re.sub(r"mlp\.switch_mlp\.(\w+)_proj\.weight", r"mlp.experts.\1", short)
        if module + ".scales" in where:
            q = quantization.get(module, quantization)
            scales, biases = lazy[module + ".scales"], lazy[module + ".biases"]
            if scales.ndim == 2:
                # MLX's product converts these to the input's type on every
                # call (two launches a product, 64 MB a token for the head).
                scales, biases = scales.astype(mx.float32), biases.astype(mx.float32)
            packed = Packed(lazy[name], scales, biases, q["bits"], q["group_size"])
            if NARROW and packed.bits == 8 and any(part in short for part in NARROWED):
                packed = narrowed(packed)
            out[short] = packed
        elif short.endswith("conv1d.weight"):
            out[short] = lazy[name].astype(mx.float32).reshape(where[name][2][0], -1)
        elif where[name][1] == "BF16":
            out[short] = lazy[name].astype(mx.float32)
        else:
            out[short] = lazy[name]
    for layer, parts in shards.items():
        module = f"language_model.model.{layer}{TABLE}shards.0"
        group = quantization.get(module, quantization)["group_size"]
        out[layer + "ple.table"] = Table(
            [parts[i] for i in sorted(parts)], group, scale.get(layer, 1.0)
        )
    return config["text_config"], out
