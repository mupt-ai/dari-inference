// Mark each row's chosen committed blocks (n < done) and near/closing tokens for union
// compaction (see attend_pack.metal). Exact same deterministic threshold and earliest-index
// tie-break as attend_pick.metal.
uint count = dims[0], wanted = dims[1], done = dims[2], open = dims[3], closing = dims[4];
uint R = dims[5], width = open + R;
uint t = thread_position_in_threadgroup.x, r = threadgroup_position_in_grid.y;
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint per = (count + THREADS - 1) / THREADS, first = min(t * per, count), last = min(first + per, count);
auto key = [&](uint n) {
    float s = scores[r * count + n];
    float rank = s > 0 ? s : -1.0f - float(n);
    if (n >= done && !fresh[r * max(closing, 1u) + n - done])
        return 0u;
    uint u = as_type<uint>(rank);
    return (u >> 31) ? ~u : (u | 0x80000000u);
};
threadgroup uint partial[THREADS / 32];
uint least = 0;
for (int bit = 31; bit >= 0; bit--) {
    uint candidate = least | (1u << bit), reach = 0;
    for (uint n = first; n < last; n++)
        reach += key(n) >= candidate;
    reach = simd_sum(reach);
    if (lane == 0)
        partial[simd] = reach;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    reach = 0;
    for (uint s = 0; s < THREADS / 32; s++)
        reach += partial[s];
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (reach >= wanted)
        least = candidate;
}
uint above = 0, tied = 0;
for (uint n = first; n < last; n++) {
    uint k = key(n);
    above += k > least && k > 0;
    tied += k == least && k > 0;
}
threadgroup uint before_above[THREADS], before_tied[THREADS];
before_above[t] = above;
before_tied[t] = tied;
threadgroup_barrier(mem_flags::mem_threadgroup);
uint a = 0, b = 0, total_above = 0;
for (uint s = 0; s < THREADS; s++) {
    if (s < t) {
        a += before_above[s];
        b += before_tied[s];
    }
    total_above += before_above[s];
}
threadgroup bool fresh_chosen[16];
if (t < 16)
    fresh_chosen[t] = false;
threadgroup_barrier(mem_flags::mem_threadgroup);
for (uint n = first; n < last; n++) {
    uint k = key(n);
    bool pick = false;
    if (k > 0 && k >= least) {
        uint slot = k > least ? a++ : total_above + b++;
        pick = slot < wanted;
    }
    if (n < done)
        row_blk[r * done + n] = pick ? 1 : 0;
    else if (pick)
        fresh_chosen[n - done] = true;
}
threadgroup_barrier(mem_flags::mem_threadgroup);
for (uint j = t; j < width; j += THREADS) {
    bool on = near[r * width + j];
    for (uint f = 0; f < closing; f++)
        on = on || (fresh_chosen[f] && spans[f * width + j]);
    row_near[r * width + j] = on ? 1 : 0;
}
