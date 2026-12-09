// Attention scores of a few rows against keys where they lie in the storage: `index[row, j]`
// names the tokens a row attends to (NONE for a slot it does not use), so nothing is gathered or
// masked. A simdgroup scores SHARE tokens for G heads of one row that share their keys, each key
// read once for them: a lane takes a slice of the dimensions of each. A thread's own loop is slow
// on a GPU however little it does, and a thread with too little to do costs more to start than
// to run.
// (MLX passes small inputs in another address space than large ones: no pointers to them here.)
constexpr uint NONE = 0xffffffff, PER = HD < 32 ? 1 : HD / 32;
uint first = thread_position_in_grid.x / 32 * SHARE, heads = thread_position_in_grid.y * G;
uint row = thread_position_in_grid.z, lane = thread_index_in_simdgroup;
uint count = index_shape[1], stored = k_shape[2], kv = heads / (NH / KVH);
float mine[G][PER];
for (uint h = 0; h < G; h++) {
    uint a = (row * NH + heads + h) * HD + lane * PER;
    for (uint d = 0; d < PER; d++)
        mine[h][d] = lane * PER < HD ? q[a + d] : 0;
}
for (uint s = 0; s < SHARE && first + s < count; s++) {
    uint t = index[row * count + first + s];
    float sum[G];
    for (uint h = 0; h < G; h++)
        sum[h] = 0;
    if (t != NONE && lane * PER < HD) {
        uint b = (kv * stored + t) * HD + lane * PER;
        for (uint d = 0; d < PER; d++) {
            float key = k[b + d];
            for (uint h = 0; h < G; h++)
                sum[h] += mine[h][d] * key;
        }
    }
    for (uint h = 0; h < G; h++) {
        float all = simd_sum(sum[h]);
        if (lane == h)
            scores[(row * NH + heads + h) * count + first + s] =
                t == NONE ? -INFINITY : all * rsqrt(float(HD));
    }
}
