// Fused attention input preparation for a prompt chunk: reads `read` [R, WIDTH] directly in
// its projection precision, computes float32 RMS norm and partial RoPE for Q, K, and index_Q,
// and writes Q [1, NH, R, HD] (OUT), K/KH [1, KVH, R, HD] (float/OUT), V/VH [1, KVH, R, HD]
// (float/OUT), and index_Q [R, NQ, ID] (OUT) in their final transposed layouts.
constexpr uint Q_END = NH * 2 * HD;
constexpr uint K_END = Q_END + KVH * HD;
constexpr uint V_END = K_END + KVH * HD;
constexpr uint SG = HD / 32;
constexpr uint HALF_R = ROPE / 2;
uint head = threadgroup_position_in_grid.x;
uint r = threadgroup_position_in_grid.y;
uint d = thread_position_in_threadgroup.x;
uint sg = d >> 5;
uint count = rows[0];

if (head >= NH + KVH && head < NH + 2 * KVH) {
    uint vh_i = head - NH - KVH;
    float val = float(read[r * WIDTH + K_END + vh_i * HD + d]);
    uint at = (vh_i * count + r) * HD + d;
    v_out[at] = val;
    vh_out[at] = OUT(val);
    return;
}

threadgroup float partial[SG];
threadgroup float buf[ROPE];
float val;
uint dim;
if (head < NH) {
    val = float(read[r * WIDTH + head * 2 * HD + d]);
    dim = HD;
} else if (head < NH + KVH) {
    uint kh_i = head - NH;
    val = float(read[r * WIDTH + Q_END + kh_i * HD + d]);
    dim = HD;
} else {
    uint iq_i = head - NH - 2 * KVH;
    val = (d < ID) ? float(read[r * WIDTH + V_END + iq_i * ID + d]) : 0.0f;
    dim = ID;
}

float sq = simd_sum(val * val);
if (thread_index_in_simdgroup == 0)
    partial[sg] = sq;
threadgroup_barrier(mem_flags::mem_threadgroup);
float hsq = 0.0f;
#pragma unroll
for (uint i = 0; i < SG; i++)
    hsq += partial[i];
float inv = rsqrt(hsq / float(dim) + 1e-6f);
if (head < NH) {
    val *= inv * (1.0f + q_norm[d]);
} else if (head < NH + KVH) {
    val *= inv * (1.0f + k_norm[d]);
} else if (d < ID) {
    val *= inv * (1.0f + iq_norm[d]);
}

if (d < ROPE)
    buf[d] = val;
threadgroup_barrier(mem_flags::mem_threadgroup);
if (d < ROPE) {
    float c = cos[r * ROPE + d];
    float s = sin[r * ROPE + d];
    float partner = (d < HALF_R) ? -buf[d + HALF_R] : buf[d - HALF_R];
    val = val * c + partner * s;
}

if (head < NH) {
    q_out[(head * count + r) * HD + d] = OUT(val);
} else if (head < NH + KVH) {
    uint kh_i = head - NH;
    uint at = (kh_i * count + r) * HD + d;
    k_out[at] = val;
    kh_out[at] = OUT(val);
} else if (d < ID) {
    uint iq_i = head - NH - 2 * KVH;
    iq_out[(r * NQ + iq_i) * ID + d] = OUT(val);
}
