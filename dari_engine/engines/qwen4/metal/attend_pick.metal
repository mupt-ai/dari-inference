// The tokens each of a few rows attends to, for attend_scores.metal: the tokens of its
// `dims[1]` best-scored blocks among those committed before (block scores `scores` [R, count],
// a block's tokens GROUP in a row), then its near tokens (the open block's and the rows', `near`
// [R, open + R]) and the tokens of any block this forward closes that it chose (`fresh` [R,
// closing]: whether a closing block is above the row; `spans` [closing, open + R]: its tokens).
// A block scored 0 (every head below 0) ranks below every positive one, the earliest first. A
// threadgroup is one row; the last chosen block's key is found bit by bit as in
// attend_chosen.metal, and blocks tied with it fill what the budget leaves, the earliest first.
// Slots past the chosen tokens are NONE. One launch in place of a dozen small ones a layer.
constexpr uint NONE = 0xffffffff;
uint count = dims[0], wanted = dims[1], done = dims[2], open = dims[3], closing = dims[4];
uint R = dims[5], width = open + R, far = wanted * GROUP;
uint t = thread_position_in_threadgroup.x, r = threadgroup_position_in_grid.y;
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint per = (count + THREADS - 1) / THREADS, first = min(t * per, count), last = min(first + per, count);
auto key = [&](uint n) {
    float s = scores[r * count + n];
    float rank = s > 0 ? s : -1.0f - float(n);
    if (n >= done && !fresh[r * max(closing, 1u) + n - done])
        return 0u;  // below every real key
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
// Above the threshold first, then the tied, each in block order: a prefix sum of each.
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
device uint *out = index + r * (far + width);
for (uint n = first; n < last; n++) {
    uint k = key(n);
    if (k == 0 || k < least)
        continue;
    uint slot = k > least ? a++ : total_above + b++;
    if (slot >= wanted)
        continue;
    if (n < done) {
        for (uint g = 0; g < GROUP; g++)
            out[slot * GROUP + g] = n * GROUP + g;
    } else {
        fresh_chosen[n - done] = true;
        for (uint g = 0; g < GROUP; g++)
            out[slot * GROUP + g] = NONE;  // its tokens are among the near ones
    }
}
threadgroup_barrier(mem_flags::mem_threadgroup);
// The slots no block took.
uint taken = 0;
for (uint s = 0; s < THREADS; s++)
    taken += before_above[s] + before_tied[s];
taken = min(taken, wanted);
for (uint j = taken * GROUP + t; j < far; j += THREADS)
    out[j] = NONE;
for (uint j = t; j < width; j += THREADS) {
    bool on = near[r * width + j];
    for (uint f = 0; f < closing; f++)
        on = on || (fresh_chosen[f] && spans[f * width + j]);
    out[far + j] = on ? done * GROUP + j : NONE;
}
