// Attention scores of a few rows against keys where they lie in the storage: `index[row, j]`
// names the tokens a row attends to (NONE for a slot it does not use), so nothing is gathered or
// masked. A simdgroup scores SHARE tokens for one head of one row: a lane takes a slice of the
// dimensions of each. A thread's own loop is slow on a GPU however little it does, and a thread
// with too little to do costs more to start than to run.
// (MLX passes small inputs in another address space than large ones: no pointers to them here.)
constexpr uint NONE = 0xffffffff, PER = HD < 32 ? 1 : HD / 32;
uint first = thread_position_in_grid.x / 32 * SHARE, head = thread_position_in_grid.y;
uint row = thread_position_in_grid.z, lane = thread_index_in_simdgroup;
uint count = index_shape[1], stored = k_shape[2], kv = head / (NH / KVH);
uint a = (row * NH + head) * HD + lane * PER;
float mine[PER];
for (uint d = 0; d < PER; d++)
    mine[d] = lane * PER < HD ? q[a + d] : 0;
for (uint s = 0; s < SHARE && first + s < count; s++) {
    uint t = index[row * count + first + s];
    float sum = 0;
    if (t != NONE && lane * PER < HD) {
        uint b = (kv * stored + t) * HD + lane * PER;
        for (uint d = 0; d < PER; d++)
            sum += mine[d] * k[b + d];
    }
    sum = simd_sum(sum);
    if (lane == 0)
        scores[(row * NH + head) * count + first + s] = t == NONE ? -INFINITY : sum * rsqrt(float(HD));
}
