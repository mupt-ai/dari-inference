// The blocks each row of a prompt chunk attends to: `chosen` [R, N] marks a row's `dims[1]`
// highest-ranked blocks of `rank` [R, N] (-inf: not the row's to choose). A threadgroup is one
// row. Floats order as the unsigned keys below, and the key of the last block chosen is built
// bit by bit, highest first: a bit stays set while enough keys reach the candidate. Blocks tied
// with the last are all chosen. Nothing here is sized by N, so every context runs one kernel.
uint N = dims[0], wanted = dims[1];
uint t = thread_position_in_grid.x, r = thread_position_in_grid.y;
uint per = (N + GROUP - 1) / GROUP, first = min(t * per, N), last = min(first + per, N);
const device float *row = rank + r * N;
threadgroup uint partial[GROUP / 32];
uint least = 0;
for (int bit = 31; bit >= 0; bit--) {
    uint candidate = least | (1u << bit), reach = 0;
    for (uint n = first; n < last; n++) {
        uint u = as_type<uint>(row[n]);
        reach += ((u >> 31) ? ~u : (u | 0x80000000u)) >= candidate;
    }
    reach = simd_sum(reach);
    if (thread_index_in_simdgroup == 0)
        partial[simdgroup_index_in_threadgroup] = reach;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    reach = 0;
    for (uint s = 0; s < GROUP / 32; s++)
        reach += partial[s];
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (reach >= wanted)
        least = candidate;
}
for (uint n = first; n < last; n++) {
    uint u = as_type<uint>(row[n]);
    chosen[r * N + n] = ((u >> 31) ? ~u : (u | 0x80000000u)) >= least && row[n] > -INFINITY;
}
