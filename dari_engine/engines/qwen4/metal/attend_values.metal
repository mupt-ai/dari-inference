// The values of the tokens `index` names (see attend_scores.metal) summed by their weights: a
// simdgroup sums WIDE value dimensions for G heads of one row that share their values, its lanes
// sharing the tokens (each token's values are then read WIDE at a time, not one a thread, and
// once for the G heads).
constexpr uint NONE = 0xffffffff;
uint c = thread_position_in_grid.x / 32 * WIDE, heads = thread_position_in_grid.y * G;
uint row = thread_position_in_grid.z, lane = thread_index_in_simdgroup;
uint count = index_shape[1], stored = v_shape[2], kv = heads / (NH / KVH);
uint tokens = row * count, weights = (row * NH + heads) * count, base = kv * stored * HD + c;
float sum[G][WIDE];
for (uint h = 0; h < G; h++)
    for (uint d = 0; d < WIDE; d++)
        sum[h][d] = 0;
for (uint j = lane; j < count; j += 32) {
    uint t = index[tokens + j];
    if (t == NONE)
        continue;
    float value[WIDE];
    for (uint d = 0; d < WIDE; d++)
        value[d] = v[base + t * HD + d];
    for (uint h = 0; h < G; h++) {
        float w = weight[weights + h * count + j];
        for (uint d = 0; d < WIDE; d++)
            sum[h][d] += w * value[d];
    }
}
for (uint h = 0; h < G; h++)
    for (uint d = 0; d < WIDE; d++) {
        float all = simd_sum(sum[h][d]);
        if (lane == 0 && c + d < HD)
            out[(row * NH + heads + h) * HD + c + d] = all;
    }
