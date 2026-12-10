"""Routed experts for a few rows, on packed weights where they lie.

MLX would gather each route's three matrices into a batch first, copying every
selected expert before reading it; these kernels read the weight rows in
place, in two launches a layer.
"""

from importlib.resources import files

import mlx.core as mx

from .weights import Packed


def shader(name):
    return files(__package__).joinpath("metal", name).read_text(encoding="utf-8")


_expand = mx.fast.metal_kernel(
    name="qwen4_routed_expand",
    input_names=[
        "x",
        "gate",
        "gate_scales",
        "gate_biases",
        "up",
        "up_scales",
        "up_biases",
        "own",
        "own_scales",
        "own_biases",
        "experts",
    ],
    output_names=["out"],
    source=shader("routed_expand.metal"),
)

_contract = mx.fast.metal_kernel(
    name="qwen4_routed_contract",
    input_names=[
        "y",
        "down",
        "down_scales",
        "down_biases",
        "own",
        "own_scales",
        "own_biases",
        "experts",
        "coeff",
    ],
    output_names=["out"],
    source=shader("routed_contract.metal"),
)

_scores = mx.fast.metal_kernel(
    name="qwen4_route_scores",
    input_names=["x", "w"],
    output_names=["logits"],
    source=shader("route_scores.metal"),
)

_pick = mx.fast.metal_kernel(
    name="qwen4_route_pick",
    input_names=["logits"],
    output_names=["index", "weight"],
    source=shader("route_pick.metal"),
)

_plan = mx.fast.metal_kernel(
    name="qwen4_route_plan",
    input_names=["logits"],
    output_names=["coeff", "slots", "counts", "active"],
    source=shader("route_plan.metal"),
)

_grouped_expand = mx.fast.metal_kernel(
    name="qwen4_grouped_expand",
    input_names=[
        "x",
        "gate",
        "gate_scales",
        "gate_biases",
        "up",
        "up_scales",
        "up_biases",
        "own",
        "own_scales",
        "own_biases",
        "slots",
        "counts",
        "active",
    ],
    output_names=["out"],
    header=shader("grouped_expand_helpers.metal"),
    source=shader("grouped_expand.metal").replace("IN_T", "float"),
)

_grouped_contract = mx.fast.metal_kernel(
    name="qwen4_grouped_contract",
    input_names=[
        "y",
        "down",
        "down_scales",
        "down_biases",
        "own",
        "own_scales",
        "own_biases",
        "slots",
        "counts",
        "active",
        "coeff",
    ],
    output_names=["out"],
    header=shader("grouped_contract_helpers.metal"),
    source=shader("grouped_contract.metal").replace("IN_T", "float"),
)

_grouped_sum = mx.fast.metal_kernel(
    name="qwen4_grouped_sum",
    input_names=["tmp"],
    output_names=["out"],
    source=shader("grouped_sum.metal"),
)

LANES = 8  # Lanes per output channel in 1..4-route matvecs (8*16B = 128B line).
RPL = 2  # Output channels per lane group ((32 / LANES) * RPL == 8 channels/simd).
SIMDGROUPS = 2  # Simdgroups per threadgroup (16 output channels per threadgroup).

# The tile kernels by the type their matrices hold.
_tiled_expand, _tiled_contract = (
    {
        real: mx.fast.metal_kernel(
            name=f"qwen4_tiled_{name}_{real}",
            input_names=inputs,
            output_names=["out"],
            source=shader(f"tiled_{name}.metal").replace("REAL", real),
        )
        for real in ("float", "half")
    }
    for name, inputs in (
        (
            "expand",
            ["x", "source", "gate", "gate_scales", "gate_biases", "up", "up_scales", "up_biases", "tile_expert"],
        ),
        ("contract", ["y", "down", "down_scales", "down_biases", "tile_expert"]),
    )
)

CH = 2  # Groups of eight channels a threadgroup: the inputs it loads serve them all.
SPLIT = 2  # Simdgroups splitting the inputs of a tile's channels.

ROWS = 4  # Output channels a simdgroup owns: the inputs it loads serve them all.
GROUP = 64  # Threads a threadgroup.


def fits(gate, down):
    return gate.bits == 4 and gate.group == 64 and down.bits == 4 and down.group == 64


def join_experts(gate, up):
    """Join 3D expert gate and up matrices [E, inter, K] into one [E, 2*inter, K]."""
    if not isinstance(gate, Packed):
        return mx.concatenate([gate, up], axis=1)
    assert (gate.bits, gate.group) == (up.bits, up.group)
    return Packed(
        mx.concatenate([gate.weight, up.weight], axis=1),
        mx.concatenate([gate.scales, up.scales], axis=1),
        mx.concatenate([gate.biases, up.biases], axis=1),
        gate.bits,
        gate.group,
    )


def pick(logits, top):
    """Top-`top` experts and softmax weights plus the shared expert's sigmoid
    weight from precomputed router+shared logits [rows, E + 1]."""
    rows, n = logits.shape
    index, weight = _pick(
        inputs=[logits],
        template=[("E", n - 1), ("TOP", top)],
        grid=(32, rows, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(rows, top + 1), (rows, top + 1)],
        output_dtypes=[mx.uint32, mx.float32],
    )
    return index[:, :top], weight[:, :top], weight[:, top:]


def route(x, w, top):
    """For a few rows of x, their routes by the router `w` (a float row per
    expert, then the shared expert's gate): the `top` likeliest experts with
    their softmax, and last the shared expert (numbered after the others)
    with the sigmoid of its gate. [rows, top + 1] each."""
    rows, k = x.shape
    n = w.shape[0]
    logits = _scores(
        inputs=[x, w],
        template=[("R", rows), ("K", k), ("N", n)],
        grid=(32 * n, 1, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(rows, n)],
        output_dtypes=[mx.float32],
    )[0]
    return _pick(
        inputs=[logits],
        template=[("E", n - 1), ("TOP", top)],
        grid=(32, rows, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(rows, top + 1), (rows, top + 1)],
        output_dtypes=[mx.uint32, mx.float32],
    )


def fused(gate, own, own_down):
    """Whether the shared expert can go through the routed kernels: packed
    like the experts are."""
    return all(
        isinstance(p, Packed) and p.bits == 4 and p.group == 64
        for p in (gate, own, own_down)
    )


def fused_moe(x, w, gate, up, down, own, own_down, top):
    """Route and run up to 16 rows through the active experts and shared
    expert, reading each active expert's 4-bit weights once for all rows that
    picked it. With `up is None`, `gate` holds gate and up joined along axis 1."""
    rows, k = x.shape
    joined = up is None
    count = gate.shape[0]
    inter = gate.shape[1] // 2 if joined else gate.shape[1]
    stride = 2 * inter if joined else inter
    up_off = inter if joined else 0
    up = gate if joined else up
    slots_per = top + 1
    active_cap = min(count, rows * top) + 1
    logits = _scores(
        inputs=[x, w],
        template=[("R", rows), ("K", k), ("N", w.shape[0])],
        grid=(32 * w.shape[0], 1, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(rows, w.shape[0])],
        output_dtypes=[mx.float32],
    )[0]
    coeff, slots, counts, active = _plan(
        inputs=[logits],
        template=[("E", count), ("R", rows), ("TOP", top), ("S", active_cap)],
        grid=(256, 1, 1),
        threadgroup=(256, 1, 1),
        output_shapes=[(rows, slots_per), (count + 1, rows), (count + 1,), (active_cap,)],
        output_dtypes=[mx.float32, mx.uint32, mx.uint32, mx.uint32],
    )
    y = _grouped_expand(
        inputs=[
            x,
            gate.weight,
            gate.scales,
            gate.biases,
            up.weight,
            up.scales,
            up.biases,
            own.weight,
            own.scales,
            own.biases,
            slots,
            counts,
            active,
        ],
        template=[
            ("K", k),
            ("N", inter),
            ("E", count),
            ("L", rows),
            ("SLOTS", slots_per),
            ("LANES", LANES),
            ("RPL", RPL),
            ("SIMDGROUPS", SIMDGROUPS),
            ("STRIDE", stride),
            ("UP_OFF", up_off),
        ],
        grid=(32 * SIMDGROUPS * (inter // (8 * SIMDGROUPS)), active_cap, 1),
        threadgroup=(32 * SIMDGROUPS, 1, 1),
        output_shapes=[(rows * slots_per, inter)],
        output_dtypes=[mx.float32],
    )[0]
    tmp = _grouped_contract(
        inputs=[
            y,
            down.weight,
            down.scales,
            down.biases,
            own_down.weight,
            own_down.scales,
            own_down.biases,
            slots,
            counts,
            active,
            coeff.reshape(-1),
        ],
        template=[
            ("K", inter),
            ("N", k),
            ("E", count),
            ("L", rows),
            ("LANES", LANES),
            ("RPL", RPL),
            ("SIMDGROUPS", SIMDGROUPS),
        ],
        grid=(32 * SIMDGROUPS * (k // (8 * SIMDGROUPS)), active_cap, 1),
        threadgroup=(32 * SIMDGROUPS, 1, 1),
        output_shapes=[(rows * slots_per, k)],
        output_dtypes=[mx.float32],
    )[0]
    return _grouped_sum(
        inputs=[tmp],
        template=[("H", k), ("SLOTS", slots_per)],
        grid=(k // 4, rows, 1),
        threadgroup=(64, 1, 1),
        output_shapes=[(rows, k)],
        output_dtypes=[mx.float32],
    )[0]


def routed(x, gate, up, down, index, weight, own=None, own_down=None):
    """sum_s weight[r, s] * down[e] (silu(gate[e] x_r) * up[e] x_r), e = index[r, s].
    With `up is None`, `gate` holds gate and up joined along axis 1 [E, 2*inter, K].
    With `own` (the shared expert's gate and up rows as one matrix) and
    `own_down`, a route numbered past the experts goes through those."""
    rows, k = x.shape
    slots = index.shape[1]
    joined = up is None
    inter = gate.shape[1] // 2 if joined else gate.shape[1]
    stride = 2 * inter if joined else inter
    up_off = inter if joined else 0
    up = gate if joined else up
    experts = index.reshape(-1).astype(mx.uint32)
    count = gate.shape[0]
    own = own or gate[0]  # Unused without the shared expert: no route names it.
    own_down = own_down or down[0]
    y = _expand(
        inputs=[
            x,
            gate.weight,
            gate.scales,
            gate.biases,
            up.weight,
            up.scales,
            up.biases,
            own.weight,
            own.scales,
            own.biases,
            experts,
        ],
        template=[
            ("K", k),
            ("N", inter),
            ("S", slots),
            ("ROWS", ROWS),
            ("E", count),
            ("STRIDE", stride),
            ("UP_OFF", up_off),
        ],
        grid=(inter // ROWS * 32, rows * slots, 1),
        threadgroup=(GROUP, 1, 1),
        output_shapes=[(rows * slots, inter)],
        output_dtypes=[mx.float32],
    )[0]
    return _contract(
        inputs=[
            y,
            down.weight,
            down.scales,
            down.biases,
            own_down.weight,
            own_down.scales,
            own_down.biases,
            experts,
            weight.reshape(-1),
        ],
        template=[("K", inter), ("N", k), ("S", slots), ("ROWS", ROWS), ("E", count)],
        grid=(k // ROWS * 32, rows, 1),
        threadgroup=(GROUP, 1, 1),
        output_shapes=[(rows, k)],
        output_dtypes=[mx.float32],
    )[0]


_tiled_plan = mx.fast.metal_kernel(
    name="qwen4_tiled_plan",
    input_names=["index", "dims"],
    output_names=["owner", "source", "where"],
    source=shader("tiled_plan.metal"),
)


def tiled(
    x,
    gate,
    up,
    down,
    index,
    weight,
    real="float",
    shared=None,
    shared_w=None,
    out_dtype=mx.float32,
):
    """The same sum for many rows: routes sorted by expert and cut into tiles of
    eight with one expert each, so each expert's weights are read once per tile
    instead of once per route. The products run in `real`. With `up is None`,
    `gate` holds gate and up joined along axis 1. When `shared` and `shared_w`
    are passed, adds `shared_w * shared` inside the sum kernel."""
    rows, slots = index.shape
    joined = up is None
    k = x.shape[1]
    inter = gate.shape[1] // 2 if joined else gate.shape[1]
    stride = 2 * inter if joined else inter
    up_off = inter if joined else 0
    up = gate if joined else up
    experts = gate.shape[0]
    count = rows * slots
    size = 8  # Routes a tile.
    capacity = (count // size + experts) * size
    if experts <= 256:
        owner, source, where = _tiled_plan(
            inputs=[
                index.reshape(-1).astype(mx.uint32),
                mx.array([count, capacity], dtype=mx.uint32),
            ],
            template=[("E", experts), ("SLOTS", slots)],
            grid=(256, 1, 1),
            threadgroup=(256, 1, 1),
            output_shapes=[(capacity // size,), (capacity,), (count,)],
            output_dtypes=[mx.uint32, mx.uint32, mx.uint32],
        )
    else:
        flat = index.reshape(-1).astype(mx.int32)
        order = mx.argsort(flat)
        by = flat[order]
        per = mx.zeros((experts,), dtype=mx.int32).at[flat].add(1)
        tiles = (per + size - 1) // size
        tile_end = mx.cumsum(tiles)
        tile_start = tile_end - tiles
        first = mx.cumsum(per) - per  # Where each expert's routes start in the order.
        position = tile_start[by] * size + (mx.arange(count) - first[by])
        source = mx.zeros((capacity,), dtype=mx.uint32)
        source[position] = (order // slots).astype(mx.uint32)
        owner = (tile_end[None, :] <= mx.arange(capacity // size)[:, None]).sum(axis=1)
        owner = owner.astype(mx.uint32)
        where = mx.zeros((count,), dtype=mx.uint32)
        where[order] = position.astype(mx.uint32)
    ch_exp = 4 if inter % 32 == 0 else CH
    ch_con = 4 if k % 32 == 0 else CH
    real_dtype = mx.float16 if real == "half" else mx.float32
    y = _tiled_expand[real](
        inputs=[
            x,
            source,
            gate.weight,
            gate.scales,
            gate.biases,
            up.weight,
            up.scales,
            up.biases,
            owner,
        ],
        template=[
            ("K", k),
            ("N", inter),
            ("E", experts),
            ("SPLIT", SPLIT),
            ("CH", ch_exp),
            ("STRIDE", stride),
            ("UP_OFF", up_off),
        ],
        grid=(32 * SPLIT * (inter // 8 // ch_exp), capacity // size, 1),
        threadgroup=(32 * SPLIT, 1, 1),
        output_shapes=[(capacity, inter)],
        output_dtypes=[real_dtype],
    )[0]
    done = _tiled_contract[real](
        inputs=[y, down.weight, down.scales, down.biases, owner],
        template=[("K", inter), ("N", k), ("E", experts), ("SPLIT", 1), ("CH", ch_con)],
        grid=(32 * (k // 8 // ch_con), capacity // size, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(capacity, k)],
        output_dtypes=[real_dtype],
    )[0]
    has_shared = shared is not None and shared_w is not None
    sh = shared if has_shared else done[:1]
    sw = shared_w.reshape(-1) if has_shared else weight[:1, 0]
    return _sum(
        inputs=[done, where, weight, sh, sw],
        template=[
            ("H", k),
            ("SLOTS", slots),
            ("HAS_SHARED", int(has_shared)),
            ("OUT", out_dtype),
        ],
        grid=(k, rows, 1),
        threadgroup=(min(k, 256), 1, 1),
        output_shapes=[(rows, k)],
        output_dtypes=[out_dtype],
    )[0]


_sum = mx.fast.metal_kernel(
    name="qwen4_routed_sum",
    input_names=["sorted", "at", "weight", "shared", "shared_w"],
    output_names=["out"],
    source=shader("routed_sum.metal"),
)

_grouped_plan = mx.fast.metal_kernel(
    name="qwen4_grouped_plan",
    input_names=["index", "dims"],
    output_names=["sorted_experts", "src_rows", "inv"],
    source=shader("grouped_plan.metal"),
)


@mx.compile
def _gated_3d(gu, inter):
    a = gu[..., :inter]
    return a * mx.sigmoid(a) * gu[..., inter:]


BATCHED = 1024
FILLED = 768


def grouped(x, gate, up, down, index, weight, dtype, shared=None, shared_w=None):
    """The same sum for many rows: the routes sorted by expert, so MLX's
    batched product reads each expert's weights once, in `dtype`. With `up is
    None`, `gate` holds gate and up joined along axis 1 so `xs` is read once.
    When `shared` and `shared_w` are passed, adds `shared_w * shared` in the
    sum kernel."""
    rows, slots = index.shape
    experts = gate.shape[0]
    flat = index.reshape(-1)
    if FILLED <= flat.size < BATCHED:
        # MLX's product is much faster from BATCHED routes: a few less are
        # filled up with repeats of one, which the sum does not read.
        flat = mx.concatenate([flat, mx.broadcast_to(flat[-1:], (BATCHED - flat.size,))])
    if experts <= 256:
        count = flat.size
        sorted_experts, src_rows, inv = _grouped_plan(
            inputs=[
                flat.astype(mx.uint32),
                mx.array([count, rows], dtype=mx.uint32),
            ],
            template=[("E", experts), ("SLOTS", slots)],
            grid=(256, 1, 1),
            threadgroup=(256, 1, 1),
            output_shapes=[(count,), (count,), (count,)],
            output_dtypes=[mx.uint32, mx.uint32, mx.uint32],
        )
    else:
        order = mx.argsort(flat)
        sorted_experts = flat[order]
        src_rows = mx.minimum(order // slots, rows - 1)
        inv = mx.argsort(order).astype(mx.uint32)

    def product(v, p):
        return mx.gather_qmm(
            v,
            p.weight,
            p.scales,
            p.biases,
            rhs_indices=sorted_experts,
            transpose=True,
            group_size=p.group,
            bits=p.bits,
            sorted_indices=True,
        )

    xs = x.astype(dtype)[src_rows][:, None, :]
    if up is None:
        inter = gate.shape[1] // 2
        y = _gated_3d(product(xs, gate), inter)
    else:
        a = product(xs, gate)
        y = a * mx.sigmoid(a) * product(xs, up)
    out = product(y, down)
    has_shared = shared is not None and shared_w is not None
    sh = shared if has_shared else out[:1, 0, :]
    sw = shared_w.reshape(-1) if has_shared else weight[:1, 0]
    return _sum(
        inputs=[out, inv[: rows * slots], weight, sh, sw],
        template=[
            ("H", out.shape[-1]),
            ("SLOTS", slots),
            ("HAS_SHARED", int(has_shared)),
            ("OUT", dtype),
        ],
        grid=(out.shape[-1], rows, 1),
        threadgroup=(min(out.shape[-1], 256), 1, 1),
        output_shapes=[(rows, out.shape[-1])],
        output_dtypes=[dtype],
    )[0]
