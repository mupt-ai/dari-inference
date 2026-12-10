// Up to 16 input rows times 4- or 8-bit affine weights (group 64), reading each weight once
// across all M rows (TILES=1 for M<=8, TILES=2 for 9..16) and reusing loaded inputs across CH
// groups of 8 output channels. Exact float32 accumulation.
constexpr uint P = 128 / BITS, BLOCK = 4 * P, BYTES = K * BITS / 8;
static_assert(K % BLOCK == 0, "inputs must fill whole blocks");
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint qid = lane / 4, fm = (qid & 4) + (lane / 2) % 4, fn = (qid & 2) * 2 + (lane % 2) * 2;
uint n0 = threadgroup_position_in_grid.x * (8 * CH);
const device float *xs[TILES * 2];
bool live[TILES * 2];
for (uint tl = 0; tl < TILES; tl++) {
    uint r0 = tl * 8 + fn, r1 = r0 + 1;
    live[tl * 2] = r0 < M;
    live[tl * 2 + 1] = r1 < M;
    xs[tl * 2] = a + min(r0, uint(M - 1)) * K;
    xs[tl * 2 + 1] = a + min(r1, uint(M - 1)) * K;
}
simdgroup_float8x8 acc[CH][TILES];
for (uint ch = 0; ch < CH; ch++)
    for (uint tl = 0; tl < TILES; tl++)
        acc[ch][tl] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
for (uint kb = simd * BLOCK; kb < K; kb += SPLIT * BLOCK) {
    uint xk = kb + (fm / 2) * P + (fm % 2) * (P / 2);
    uint4 packed[CH];
    float sc[CH], bi[CH];
    for (uint ch = 0; ch < CH; ch++) {
        uint channel = min(n0 + ch * 8 + fm, uint(N - 1));
        packed[ch] = *(const device uint4 *)((const device uchar *)w + channel * BYTES + (fn / 2) * 16 + kb * BITS / 8);
        uint g = (channel * K + kb + (fn / 2) * P) / 64;
        sc[ch] = float(scales[g]);
        bi[ch] = float(biases[g]);
    }
#pragma unroll
    for (uint c = 0; c < P / 8; c++) {
        float4 xv[TILES * 2];
        for (uint r = 0; r < TILES * 2; r++)
            xv[r] = *(const device float4 *)(xs[r] + xk + c * 4);
#pragma unroll
        for (uint j = 0; j < 4; j++) {
            uint t = c * 4 + j;
            for (uint ch = 0; ch < CH; ch++) {
                uint lo, hi;
                if (BITS == 8) {
                    lo = (packed[ch][t / 4] >> (8 * (t % 4))) & 0xff;
                    hi = (packed[ch][2 + t / 4] >> (8 * (t % 4))) & 0xff;
                } else {
                    lo = (packed[ch][t / 8] >> (4 * (t % 8))) & 0xf;
                    hi = (packed[ch][2 + t / 8] >> (4 * (t % 8))) & 0xf;
                }
                simdgroup_float8x8 A;
                A.thread_elements()[0] = fma(sc[ch], float(lo), bi[ch]);
                A.thread_elements()[1] = fma(sc[ch], float(hi), bi[ch]);
                for (uint tl = 0; tl < TILES; tl++) {
                    simdgroup_float8x8 B;
                    B.thread_elements()[0] = xv[tl * 2][j];
                    B.thread_elements()[1] = xv[tl * 2 + 1][j];
                    simdgroup_multiply_accumulate(acc[ch][tl], A, B, acc[ch][tl]);
                }
            }
        }
    }
}
for (uint ch = 0; ch < CH; ch++) {
    uint out_ch = n0 + ch * 8 + fm;
    for (uint tl = 0; tl < TILES; tl++) {
        float2 c2 = float2(acc[ch][tl].thread_elements()[0], acc[ch][tl].thread_elements()[1]);
        if (SPLIT > 1) {
            threadgroup float2 parts[SPLIT][32];
            parts[simd][lane] = c2;
            threadgroup_barrier(mem_flags::mem_threadgroup);
            if (simd == 0)
                for (uint s = 1; s < SPLIT; s++)
                    c2 += parts[s][lane];
            threadgroup_barrier(mem_flags::mem_threadgroup);
        }
        if (simd == 0 && out_ch < N) {
            uint r0 = tl * 8 + fn, r1 = r0 + 1;
            if (live[tl * 2]) out[r0 * N + out_ch] = c2.x;
            if (live[tl * 2 + 1]) out[r1 * N + out_ch] = c2.y;
        }
    }
}
