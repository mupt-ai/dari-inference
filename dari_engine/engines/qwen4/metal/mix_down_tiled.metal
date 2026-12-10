// Fused tiled hyper-connection down + inject projection for 2..16 rows (8-bit affine weights,
// group 64): computes silu(down * n / 4) and 2 * sigmoid(inject * n / 4) in one launch, reading
// weights once per 8-row tile (grid.y) via 8x8 simdgroup matrix tiles split SPLIT ways over K.
constexpr uint P = 16, BLOCK = 64, BYTES = K;
static_assert(K % BLOCK == 0, "inputs must fill whole blocks");
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint qid = lane / 4, fm = (qid & 4) + (lane / 2) % 4, fn = (qid & 2) * 2 + (lane % 2) * 2;
uint n0 = threadgroup_position_in_grid.x * 8, channel = min(n0 + fm, uint(N - 1));
uint r_base = threadgroup_position_in_grid.y * 8;
uint r0 = r_base + fn, r1 = r0 + 1;
bool live0 = r0 < M, live1 = r1 < M;
const device uchar *weights = (const device uchar *)w + channel * BYTES + (fn / 2) * 16;
const device float *x0 = n + min(r0, uint(M - 1)) * K;
const device float *x1 = n + min(r1, uint(M - 1)) * K;
simdgroup_float8x8 acc = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
for (uint kb = simd * BLOCK; kb < K; kb += SPLIT * BLOCK) {
    uint4 packed = *(const device uint4 *)(weights + kb);
    uint g = (channel * K + kb + (fn / 2) * P) / 64;
    float scale = float(scales[g]), bias = float(biases[g]);
    uint xk = kb + (fm / 2) * P + (fm % 2) * (P / 2);
#pragma unroll
    for (uint c = 0; c < 2; c++) {
        float4 xv0 = *(const device float4 *)(x0 + xk + c * 4);
        float4 xv1 = *(const device float4 *)(x1 + xk + c * 4);
#pragma unroll
        for (uint j = 0; j < 4; j++) {
            uint t = c * 4 + j;
            uint lo = (packed[t / 4] >> (8 * (t % 4))) & 0xff;
            uint hi = (packed[2 + t / 4] >> (8 * (t % 4))) & 0xff;
            simdgroup_float8x8 A, B;
            A.thread_elements()[0] = fma(scale, float(lo), bias);
            A.thread_elements()[1] = fma(scale, float(hi), bias);
            B.thread_elements()[0] = xv0[j];
            B.thread_elements()[1] = xv1[j];
            simdgroup_multiply_accumulate(acc, A, B, acc);
        }
    }
}
threadgroup float2 parts[SPLIT][32];
parts[simd][lane] = float2(acc.thread_elements()[0], acc.thread_elements()[1]);
threadgroup_barrier(mem_flags::mem_threadgroup);
if (simd != 0 || n0 + fm >= N)
    return;
uint ch = n0 + fm;
float2 v = parts[0][lane];
for (uint s = 1; s < SPLIT; s++)
    v += parts[s][lane];
float2 q = v * 0.25f;
float2 res = ch < LOW ? q / (1.0f + exp(-q)) : 2.0f / (1.0f + exp(-q));
if (ch < LOW) {
    if (live0) bottleneck[r0 * LOW + ch] = res.x;
    if (live1) bottleneck[r1 * LOW + ch] = res.y;
} else if (N > LOW) {
    uint ic = ch - LOW;
    if (live0) inject[r0 * (N - LOW) + ic] = res.x;
    if (live1) inject[r1 * (N - LOW) + ic] = res.y;
}
