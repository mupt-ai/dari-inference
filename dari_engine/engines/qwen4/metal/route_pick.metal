// A row's routes from its logits: the TOP likeliest experts (the lowest index first among equal
// logits) with the softmax over them, and last the shared expert (index E) weighted by the
// sigmoid of its gate. One simdgroup a row: each lane holds E / 32 logits.
constexpr uint PER = E / 32;
static_assert(E % 32 == 0, "the lanes of a simdgroup split the experts evenly");
uint row = thread_position_in_grid.y, lane = thread_index_in_simdgroup;
float mine[PER];
for (uint i = 0; i < PER; i++)
    mine[i] = logits[row * (E + 1) + lane * PER + i];
float best[TOP];
uint chosen[TOP];
for (uint t = 0; t < TOP; t++) {
    float v = -INFINITY;
    uint at = E;
    for (uint i = 0; i < PER; i++)
        if (mine[i] > v) {
            v = mine[i];
            at = lane * PER + i;
        }
    float top = simd_max(v);
    uint first = simd_min(v == top ? at : uint(E));
    best[t] = top;
    chosen[t] = first;
    if (first / PER == lane)
        mine[first % PER] = -INFINITY;
}
float total = 0, largest = best[0];
for (uint t = 0; t < TOP; t++) {
    best[t] = exp(best[t] - largest);
    total += best[t];
}
if (lane < TOP) {
    index[row * (TOP + 1) + lane] = chosen[lane];
    weight[row * (TOP + 1) + lane] = best[lane] / total;
}
if (lane == TOP) {
    index[row * (TOP + 1) + TOP] = E;
    weight[row * (TOP + 1) + TOP] = 1 / (1 + exp(-logits[row * (E + 1) + E]));
}
