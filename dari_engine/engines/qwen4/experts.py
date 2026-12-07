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
            ["xs", "gate", "gate_scales", "gate_biases", "up", "up_scales", "up_biases", "tile_expert"],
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


def route(x, w, top):
    """For a few rows of x, their routes by the router `w` (a float row per
    expert, then the shared expert's gate): the `top` likeliest experts with
    their softmax, and last the shared expert (numbered after the others)
    with the sigmoid of its gate. [rows, top + 1] each."""
    rows, k = x.shape
    n = w.shape[0]
    logits = _scores(
        inputs=[x, w],
        template=[("K", k), ("N", n)],
        grid=(32 * n, rows, 1),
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


def routed(x, gate, up, down, index, weight, own=None, own_down=None):
    """sum_s weight[r, s] * down[e] (silu(gate[e] x_r) * up[e] x_r), e = index[r, s].
    With `own` (the shared expert's gate and up rows as one matrix) and
    `own_down`, a route numbered past the experts goes through those."""
    rows, k = x.shape
    slots = index.shape[1]
    inter = gate.shape[1]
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
        template=[("K", k), ("N", inter), ("S", slots), ("ROWS", ROWS), ("E", count)],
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


def tiled(x, gate, up, down, index, weight, real="float"):
    """The same sum for many rows: routes sorted by expert and cut into tiles of
    eight with one expert each, so each expert's weights are read once per tile
    instead of once per route. The products run in `real`."""
    rows, slots = index.shape
    k, inter = x.shape[1], gate.shape[1]
    experts = gate.shape[0]
    flat = index.reshape(-1).astype(mx.int32)
    count = flat.size
    size = 8  # Routes a tile.
    order = mx.argsort(flat)
    by = flat[order]
    per = (flat[:, None] == mx.arange(experts)[None, :]).sum(axis=0)
    tiles = (per + size - 1) // size
    tile_end = mx.cumsum(tiles)
    tile_start = tile_end - tiles
    first = mx.cumsum(per) - per  # Where each expert's routes start in the order.
    position = tile_start[by] * size + (mx.arange(count) - first[by])
    capacity = (count // size + experts) * size
    source = mx.zeros((capacity,), dtype=mx.int32)
    source[position] = order // slots
    owner = (tile_end[None, :] <= mx.arange(capacity // size)[:, None]).sum(axis=1)
    owner = owner.astype(mx.uint32)
    y = _tiled_expand[real](
        inputs=[
            x[source],
            gate.weight,
            gate.scales,
            gate.biases,
            up.weight,
            up.scales,
            up.biases,
            owner,
        ],
        template=[("K", k), ("N", inter), ("E", experts), ("SPLIT", SPLIT), ("CH", CH)],
        grid=(32 * SPLIT * (inter // 8 // CH), capacity // size, 1),
        threadgroup=(32 * SPLIT, 1, 1),
        output_shapes=[(capacity, inter)],
        output_dtypes=[mx.float32],
    )[0]
    done = _tiled_contract[real](
        inputs=[y, down.weight, down.scales, down.biases, owner],
        template=[("K", inter), ("N", k), ("E", experts), ("SPLIT", 1), ("CH", CH)],
        grid=(32 * (k // 8 // CH), capacity // size, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(capacity, k)],
        output_dtypes=[mx.float32],
    )[0]
    where = mx.zeros((count,), dtype=mx.int32)
    where[order] = position
    return (done[where].reshape(rows, slots, k) * weight[..., None]).sum(axis=1)


_sum = mx.fast.metal_kernel(
    name="qwen4_routed_sum",
    input_names=["sorted", "at", "weight"],
    output_names=["out"],
    source=shader("routed_sum.metal"),
)


BATCHED = 1024
FILLED = 768


def grouped(x, gate, up, down, index, weight, dtype):
    """The same sum for many rows: the routes sorted by expert, so MLX's
    batched product reads each expert's weights once, in `dtype`. The sum
    reads each row's routes where the products left them. (The products
    reading each route's row where it lies, by `lhs_indices`, take twice as
    long.)"""
    rows, slots = index.shape
    flat = index.reshape(-1)
    if FILLED <= flat.size < BATCHED:
        # MLX's product is much faster from BATCHED routes: a few less are
        # filled up with repeats of one, which the sum does not read.
        flat = mx.concatenate([flat, mx.broadcast_to(flat[-1:], (BATCHED - flat.size,))])
    order = mx.argsort(flat)
    sorted_experts = flat[order]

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

    xs = x.astype(dtype)[mx.minimum(order // slots, rows - 1)][:, None, :]
    a = product(xs, gate)
    y = a * mx.sigmoid(a) * product(xs, up)
    out = product(y, down)
    return _sum(
        inputs=[out, mx.argsort(order)[: rows * slots].astype(mx.uint32), weight],
        template=[("H", out.shape[-1]), ("SLOTS", slots)],
        grid=(out.shape[-1], rows, 1),
        threadgroup=(32, 1, 1),
        output_shapes=[(rows, out.shape[-1])],
        output_dtypes=[mx.float32],
    )[0]
