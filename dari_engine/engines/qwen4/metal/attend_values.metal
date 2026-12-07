// The values of the tokens `index` names (see attend_scores.metal) summed by their weights: a
// simdgroup sums WIDE value dimensions for one head of one row, its lanes sharing the tokens
// (each token's values are then read WIDE at a time, not one a thread).
constexpr uint NONE = 0xffffffff;
uint c = thread_position_in_grid.x / 32 * WIDE, head = thread_position_in_grid.y;
uint row = thread_position_in_grid.z, lane = thread_index_in_simdgroup;
uint count = index_shape[1], stored = v_shape[2], kv = head / (NH / KVH);
uint tokens = row * count, weights = (row * NH + head) * count, base = kv * stored * HD + c;
float sum[WIDE];
for (uint d = 0; d < WIDE; d++)
    sum[d] = 0;
for (uint j = lane; j < count; j += 32) {
    uint t = index[tokens + j];
    if (t == NONE)
        continue;
    float w = weight[weights + j];
    for (uint d = 0; d < WIDE; d++)
        sum[d] += w * v[base + t * HD + d];
}
for (uint d = 0; d < WIDE; d++) {
    float all = simd_sum(sum[d]);
    if (lane == 0 && c + d < HD)
        out[(row * NH + head) * HD + c + d] = all;
}
