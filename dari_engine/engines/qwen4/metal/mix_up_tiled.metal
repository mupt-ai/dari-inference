// Fused tiled hyper-connection up + sigmoid + stream blend for 2..16 rows (8-bit affine weights,
// group 64): each simdgroup computes 8 hidden channels across all STREAMS and blends
// mean_s(sigmoid(up_s * bottleneck) * n_s) directly in registers without materializing the gate.
constexpr uint P = 16, BLOCK = 64, BYTES = K;
static_assert(K % BLOCK == 0, "inputs must fill whole blocks");
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint qid = lane / 4, fm = (qid & 4) + (lane / 2) % 4, fn = (qid & 2) * 2 + (lane % 2) * 2;
uint j0 = (threadgroup_position_in_grid.x * SIMDGROUPS + simd) * 8;
uint j = j0 + fm;
const device float *bs[TILES * 2];
bool live[TILES * 2];
for (uint tl = 0; tl < TILES; tl++) {
    uint r0 = tl * 8 + fn, r1 = r0 + 1;
    live[tl * 2] = r0 < M;
    live[tl * 2 + 1] = r1 < M;
    bs[tl * 2] = bottleneck + min(r0, uint(M - 1)) * K;
    bs[tl * 2 + 1] = bottleneck + min(r1, uint(M - 1)) * K;
}
float2 total[TILES];
for (uint tl = 0; tl < TILES; tl++)
    total[tl] = float2(0.0f);
for (uint s = 0; s < STREAMS; s++) {
    uint ch = s * H + j;
    const device uchar *weights = (const device uchar *)w + ch * BYTES + (fn / 2) * 16;
    simdgroup_float8x8 acc[TILES];
    for (uint tl = 0; tl < TILES; tl++)
        acc[tl] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
    for (uint kb = 0; kb < K; kb += BLOCK) {
        uint4 packed = *(const device uint4 *)(weights + kb);
        uint g = (ch * K + kb + (fn / 2) * P) / 64;
        float scale = float(scales[g]), bias = float(biases[g]);
        uint xk = kb + (fm / 2) * P + (fm % 2) * (P / 2);
#pragma unroll
        for (uint c = 0; c < 2; c++) {
            float4 xv[TILES * 2];
            for (uint r = 0; r < TILES * 2; r++)
                xv[r] = *(const device float4 *)(bs[r] + xk + c * 4);
#pragma unroll
            for (uint u = 0; u < 4; u++) {
                uint t = c * 4 + u;
                uint lo = (packed[t / 4] >> (8 * (t % 4))) & 0xff;
                uint hi = (packed[2 + t / 4] >> (8 * (t % 4))) & 0xff;
                simdgroup_float8x8 A;
                A.thread_elements()[0] = fma(scale, float(lo), bias);
                A.thread_elements()[1] = fma(scale, float(hi), bias);
                for (uint tl = 0; tl < TILES; tl++) {
                    simdgroup_float8x8 B;
                    B.thread_elements()[0] = xv[tl * 2][u];
                    B.thread_elements()[1] = xv[tl * 2 + 1][u];
                    simdgroup_multiply_accumulate(acc[tl], A, B, acc[tl]);
                }
            }
        }
    }
    for (uint tl = 0; tl < TILES; tl++) {
        float2 g2 = float2(acc[tl].thread_elements()[0], acc[tl].thread_elements()[1]);
        float2 sig = 1.0f / (1.0f + exp(-g2));
        uint r0 = min(tl * 8 + fn, uint(M - 1)), r1 = min(tl * 8 + fn + 1, uint(M - 1));
        float2 nv = float2(n[r0 * STREAMS * H + ch], n[r1 * STREAMS * H + ch]);
        total[tl] += sig * nv;
    }
}
for (uint tl = 0; tl < TILES; tl++) {
    float2 out2 = total[tl] * (1.0f / float(STREAMS));
    uint r0 = tl * 8 + fn, r1 = r0 + 1;
    if (live[tl * 2]) mixed[r0 * H + j] = OUT(out2.x);
    if (live[tl * 2 + 1]) mixed[r1 * H + j] = OUT(out2.y);
}
