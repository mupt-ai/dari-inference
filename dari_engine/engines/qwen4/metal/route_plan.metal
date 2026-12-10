// Plan R rows' routes in one threadgroup of 256 threads: pick each row's TOP likeliest experts
// (lowest index first on ties) with their softmax weights plus the shared expert E with its
// sigmoid gate, list each expert's routes in row order, and compact the active experts with the
// shared expert first so the heaviest expert starts immediately.
constexpr uint PER = E / 32;
static_assert(E % 32 == 0 && E <= 256, "up to 256 experts in multiples of 32");
threadgroup uint chosen[R * TOP];
threadgroup uint totals[8];
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint t = thread_position_in_threadgroup.x;
for (uint row = simd; row < R; row += 8) {
    float mine[PER];
    for (uint i = 0; i < PER; i++)
        mine[i] = logits[row * (E + 1) + lane * PER + i];
    float best[TOP];
    uint pick[TOP];
    for (uint k = 0; k < TOP; k++) {
        float v = -INFINITY;
        uint at = E;
        for (uint i = 0; i < PER; i++)
            if (mine[i] > v) {
                v = mine[i];
                at = lane * PER + i;
            }
        float hi = simd_max(v);
        uint first = simd_min(v == hi ? at : uint(E));
        best[k] = hi;
        pick[k] = first;
        if (first / PER == lane)
            mine[first % PER] = -INFINITY;
    }
    float total = 0, largest = best[0];
    for (uint k = 0; k < TOP; k++) {
        best[k] = exp(best[k] - largest);
        total += best[k];
    }
    if (lane < TOP) {
        chosen[row * TOP + lane] = pick[lane];
        coeff[row * (TOP + 1) + lane] = best[lane] / total;
    }
    if (lane == TOP)
        coeff[row * (TOP + 1) + TOP] = 1.0f / (1.0f + exp(-logits[row * (E + 1) + E]));
}
threadgroup_barrier(mem_flags::mem_threadgroup);
uint count = 0;
if (t < E) {
    for (uint r = 0; r < R; r++)
        for (uint k = 0; k < TOP; k++)
            if (chosen[r * TOP + k] == t)
                slots[t * R + count++] = r * (TOP + 1) + k;
    counts[t] = count;
}
if (t == 0) {
    counts[E] = R;
    for (uint r = 0; r < R; r++)
        slots[E * R + r] = r * (TOP + 1) + TOP;
    active[0] = E;
}
uint is_on = t < E && count > 0;
uint rank = simd_prefix_exclusive_sum(is_on);
if (lane == 31)
    totals[simd] = rank + is_on;
threadgroup_barrier(mem_flags::mem_threadgroup);
uint before = 0;
for (uint s = 0; s < simd; s++)
    before += totals[s];
uint all = 0;
for (uint s = 0; s < 8; s++)
    all += totals[s];
if (is_on) {
    uint at = 1 + before + rank;
    if (at < S)
        active[at] = t;
}
for (uint i = 1 + all + t; i < S; i += 256)
    active[i] = E + 1;
