// Compact the union of chosen committed blocks across R rows into (blk_id, blk_mask, num_blks),
// and pack per-row near flags into near_mask[open + R]. One threadgroup of 256 threads.
uint done = dims[2], width = dims[3] + dims[5];
uint t = thread_position_in_threadgroup.x;
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
for (uint j = t; j < width; j += 256) {
    uint m = 0;
    for (uint r = 0; r < R; r++)
        if (row_near[r * width + j])
            m |= (1u << r);
    near_mask[j] = m;
}
threadgroup uint totals[8];
threadgroup uint base_out;
if (t == 0)
    base_out = 0;
threadgroup_barrier(mem_flags::mem_threadgroup);
for (uint b0 = 0; b0 < done; b0 += 256) {
    uint n = b0 + t;
    uint m = 0;
    if (n < done) {
        for (uint r = 0; r < R; r++)
            if (row_blk[r * done + n])
                m |= (1u << r);
    }
    uint on = m != 0 ? 1u : 0u;
    uint rank = simd_prefix_exclusive_sum(on);
    if (lane == 31)
        totals[simd] = rank + on;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    uint before = 0;
    for (uint s = 0; s < simd; s++)
        before += totals[s];
    uint chunk_tot = 0;
    for (uint s = 0; s < 8; s++)
        chunk_tot += totals[s];
    if (on) {
        uint at = base_out + before + rank;
        blk_id[at] = n;
        blk_mask[at] = m;
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (t == 0)
        base_out += chunk_tot;
    threadgroup_barrier(mem_flags::mem_threadgroup);
}
if (t == 0)
    num_blks[0] = base_out;
