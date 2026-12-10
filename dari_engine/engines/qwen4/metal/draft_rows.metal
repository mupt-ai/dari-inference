// Up to 8 rows times a 4- or 8-bit affine matrix (group 64) for draft scoring and draft layers:
// float32 8x8 matrix tiles, CH groups of 8 output channels per simdgroup so input rows are loaded
// once across all CH groups.
constexpr uint P = 128 / BITS, BLOCK = 4 * P, BYTES = K * BITS / 8;
static_assert(K % BLOCK == 0, "inputs must fill whole blocks");
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint qid = lane / 4, fm = (qid & 4) + (lane / 2) % 4, fn = (qid & 2) * 2 + (lane % 2) * 2;
uint n0 = threadgroup_position_in_grid.x * (8 * CH);
const device float *x0 = a + min(fn, uint(M - 1)) * K;
const device float *x1 = a + min(fn + 1, uint(M - 1)) * K;
float l0 = float(fn < M), l1 = float(fn + 1 < M);
simdgroup_float8x8 acc[CH];
for (uint ch = 0; ch < CH; ch++)
    acc[ch] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
for (uint kb = simd * BLOCK; kb < K; kb += SPLIT * BLOCK) {
    uint xk = kb + (fm / 2) * P + (fm % 2) * (P / 2);
    float xv[2][P / 2];
#pragma unroll
    for (uint i = 0; i < P / 2; i += 4) {
        float4 v0 = *(const device float4 *)(x0 + xk + i) * l0;
        float4 v1 = *(const device float4 *)(x1 + xk + i) * l1;
        for (uint j = 0; j < 4; j++) {
            xv[0][i + j] = v0[j];
            xv[1][i + j] = v1[j];
        }
    }
    for (uint ch = 0; ch < CH; ch++) {
        uint channel = min(n0 + ch * 8 + fm, uint(N - 1));
        uint4 packed = *(const device uint4 *)((const device uchar *)w + channel * BYTES + (fn / 2) * 16 + kb * BITS / 8);
        uint g = (channel * K + kb + (fn / 2) * P) / 64;
        float scale = float(scales[g]), bias = float(biases[g]);
#pragma unroll
        for (uint t = 0; t < P / 2; t++) {
            uint lo, hi;
            if (BITS == 8) {
                lo = (packed[t / 4] >> (8 * (t % 4))) & 0xff;
                hi = (packed[2 + t / 4] >> (8 * (t % 4))) & 0xff;
            } else {
                lo = (packed[t / 8] >> (4 * (t % 8))) & 0xf;
                hi = (packed[2 + t / 8] >> (4 * (t % 8))) & 0xf;
            }
            simdgroup_float8x8 A, B;
            A.thread_elements()[0] = fma(scale, float(lo), bias);
            A.thread_elements()[1] = fma(scale, float(hi), bias);
            B.thread_elements()[0] = xv[0][t];
            B.thread_elements()[1] = xv[1][t];
            simdgroup_multiply_accumulate(acc[ch], A, B, acc[ch]);
        }
    }
}
for (uint ch = 0; ch < CH; ch++) {
    float2 c2 = float2(acc[ch].thread_elements()[0], acc[ch].thread_elements()[1]);
    if (SPLIT > 1) {
        threadgroup float2 parts[SPLIT][32];
        parts[simd][lane] = c2;
        threadgroup_barrier(mem_flags::mem_threadgroup);
        if (simd == 0)
            for (uint s = 1; s < SPLIT; s++)
                c2 += parts[s][lane];
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    uint out_ch = n0 + ch * 8 + fm;
    if (simd == 0 && out_ch < N) {
        if (fn < M) out[fn * N + out_ch] = c2.x;
        if (fn + 1 < M) out[(fn + 1) * N + out_ch] = c2.y;
    }
}
