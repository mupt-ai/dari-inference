// For each row r in 0..R-1 of a chain starting at position T, choose its `budget` highest-ranked
// valid complete blocks of `group` tokens (b < valid_n = min(count, (T + r + 1) / group)) and
// pack the result into `chosen_bits` [R, words] (uint32 bitmask, 32 blocks per word).
// Zero-scored blocks rank earliest-first (-1 - b), matching attend_chosen.metal bit-for-bit.
uint count = dims[0], budget = dims[1], T = dims[2], group = dims[3], words = dims[4];
uint tid = thread_position_in_threadgroup.x;
uint r = threadgroup_position_in_grid.y;
uint lane = thread_index_in_simdgroup, sg = simdgroup_index_in_threadgroup;
uint valid_n = min(count, (T + r + 1) / group);
const device float *row = scores + r * count;
device uint *out_bits = chosen_bits + r * words;

if (valid_n <= budget) {
    for (uint w = sg; w < words; w += 8) {
        uint b = w * 32 + lane;
        uint mask = simd_sum((b < valid_n) ? (1u << lane) : 0u);
        if (lane == 0)
            out_bits[w] = mask;
    }
    return;
}

threadgroup atomic_uint hist[256];
threadgroup uint chosen_bin, above_cnt;
uint prefix = 0, mask = 0, remaining = budget;

for (int shift = 24; shift >= 0; shift -= 8) {
    atomic_store_explicit(&hist[tid], 0u, memory_order_relaxed);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (uint b = tid; b < valid_n; b += 256) {
        float v = row[b];
        float rk = v > 0.0f ? v : (-1.0f - float(b));
        uint u = as_type<uint>(rk);
        uint key = (u >> 31) ? ~u : (u | 0x80000000u);
        if ((key & mask) == prefix)
            atomic_fetch_add_explicit(&hist[(key >> shift) & 0xFFu], 1u, memory_order_relaxed);
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (tid == 0) {
        uint acc = 0, found = 0;
        for (int bin = 255; bin >= 0; bin--) {
            uint c = atomic_load_explicit(&hist[bin], memory_order_relaxed);
            if (acc + c >= remaining) {
                found = uint(bin);
                break;
            }
            acc += c;
        }
        chosen_bin = found;
        above_cnt = acc;
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    prefix |= (chosen_bin << shift);
    mask |= (0xFFu << shift);
    remaining -= above_cnt;
}

uint least = prefix;
for (uint w = sg; w < words; w += 8) {
    uint b = w * 32 + lane;
    bool pick = false;
    if (b < valid_n) {
        float v = row[b];
        float rk = v > 0.0f ? v : (-1.0f - float(b));
        uint u = as_type<uint>(rk);
        uint key = (u >> 31) ? ~u : (u | 0x80000000u);
        pick = (key >= least);
    }
    uint bits = simd_sum(pick ? (1u << lane) : 0u);
    if (lane == 0)
        out_bits[w] = bits;
}
