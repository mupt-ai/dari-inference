// Fused attention input preparation for a few rows: RMS norm + partial RoPE for Q, K, and
// indexer Q, plus gate extraction and K/V transpose into storage order [1, KVH, R, HD], in one
// launch. Each threadgroup (HD threads) handles one head of one row:
//   item < NH              : Q head (and its gate slice)
//   NH <= item < NH + KVH  : K head (and its paired V head, both transposed to [KVH, R, HD])
//   else                   : indexer Q head (first ID threads active)
uint d = thread_index_in_threadgroup;
uint item = threadgroup_position_in_grid.x;
uint r = threadgroup_position_in_grid.y;
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
constexpr uint Q_END = NH * 2 * HD;
constexpr uint K_END = Q_END + KVH * HD;
constexpr uint V_END = K_END + KVH * HD;
constexpr uint SIMDS = (HD + 31) / 32;
uint width = read_shape[1];
const device float *row = read + r * width;

threadgroup float partial[SIMDS];
threadgroup float buf[HD];

if (item < NH) {
    uint h = item;
    uint q_at = h * 2 * HD + d;
    float v = row[q_at];
    gate[(r * NH + h) * HD + d] = row[q_at + HD];
    float sq = simd_sum(v * v);
    if (lane == 0) partial[simd] = sq;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    float tot = 0;
    for (uint s = 0; s < SIMDS; s++) tot += partial[s];
    buf[d] = v * rsqrt(tot / float(HD) + 1e-6f) * (1.0f + q_norm[d]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    float out_v = buf[d];
    if (d < ROT) {
        float c = cos_t[r * ROT + d], sn = sin_t[r * ROT + d];
        float other = d < ROT / 2 ? -buf[d + ROT / 2] : buf[d - ROT / 2];
        out_v = out_v * c + other * sn;
    }
    q_out[(r * NH + h) * HD + d] = out_v;
} else if (item < NH + KVH) {
    uint kh = item - NH;
    float v = row[Q_END + kh * HD + d];
    v_out[(kh * R + r) * HD + d] = row[K_END + kh * HD + d];
    float sq = simd_sum(v * v);
    if (lane == 0) partial[simd] = sq;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    float tot = 0;
    for (uint s = 0; s < SIMDS; s++) tot += partial[s];
    buf[d] = v * rsqrt(tot / float(HD) + 1e-6f) * (1.0f + k_norm[d]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    float out_v = buf[d];
    if (d < ROT) {
        float c = cos_t[r * ROT + d], sn = sin_t[r * ROT + d];
        float other = d < ROT / 2 ? -buf[d + ROT / 2] : buf[d - ROT / 2];
        out_v = out_v * c + other * sn;
    }
    k_out[(kh * R + r) * HD + d] = out_v;
} else {
    uint iqh = item - NH - KVH;
    float v = d < ID ? row[V_END + iqh * ID + d] : 0.0f;
    float sq = simd_sum(v * v);
    if (lane == 0) partial[simd] = sq;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (d >= ID)
        return;
    float tot = 0;
    for (uint s = 0; s < (ID + 31) / 32; s++) tot += partial[s];
    buf[d] = v * rsqrt(tot / float(ID) + 1e-6f) * (1.0f + iq_norm[d]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    float out_v = buf[d];
    if (d < ROT) {
        float c = cos_t[r * ROT + d], sn = sin_t[r * ROT + d];
        float other = d < ROT / 2 ? -buf[d + ROT / 2] : buf[d - ROT / 2];
        out_v = out_v * c + other * sn;
    }
    iq_out[(r * NQ + iqh) * ID + d] = out_v;
}
