// The down projection of a tile of eight routes (see tiled_expand.metal): out = y down^T for the
// tile's expert, 8 * CH output channels a threadgroup, one weight read for all eight routes.
constexpr uint P = 32, BLOCK = 128, BYTES = K / 2;
static_assert(K % BLOCK == 0, "inputs must fill whole blocks");
uint tile = threadgroup_position_in_grid.y;
uint e = tile_expert[tile];
if (e >= E)
    return;
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint qid = lane / 4, fm = (qid & 4) + (lane / 2) % 4, fn = (qid & 2) * 2 + (lane % 2) * 2;
uint n0 = threadgroup_position_in_grid.x * 8 * CH;
const device REAL *ys0 = y + (tile * 8 + fn) * K;
const device REAL *ys1 = ys0 + K;
simdgroup_matrix<REAL, 8, 8> acc[CH];
for (uint c = 0; c < CH; c++)
    acc[c] = make_filled_simdgroup_matrix<REAL, 8, 8>(REAL(0));
for (uint kb = simd * BLOCK; kb < K; kb += SPLIT * BLOCK) {
    uint xk = kb + (fm / 2) * P + (fm % 2) * (P / 2);
    REAL x[2][P / 2];
#pragma unroll
    for (uint i = 0; i < P / 2; i += 4) {
        vec<REAL, 4> a = *(const device vec<REAL, 4> *)(ys0 + xk + i);
        vec<REAL, 4> d = *(const device vec<REAL, 4> *)(ys1 + xk + i);
        for (uint j = 0; j < 4; j++) {
            x[0][i + j] = a[j];
            x[1][i + j] = d[j];
        }
    }
    for (uint c = 0; c < CH; c++) {
        uint channel = e * N + n0 + c * 8 + fm;
        uint4 pd = *(const device uint4 *)((const device uchar *)down + channel * BYTES + (fn / 2) * 16 + kb / 2);
        uint g = (channel * K + kb + (fn / 2) * P) / 64;
        float s = float(down_scales[g]), b = float(down_biases[g]);
#pragma unroll
        for (uint t = 0; t < P / 2; t++) {
            uint lo = (pd[t / 8] >> (4 * (t % 8))) & 0xf, hi = (pd[2 + t / 8] >> (4 * (t % 8))) & 0xf;
            simdgroup_matrix<REAL, 8, 8> A, B;
            B.thread_elements()[0] = REAL(x[0][t]);
            B.thread_elements()[1] = REAL(x[1][t]);
            A.thread_elements()[0] = REAL(fma(s, float(lo), b));
            A.thread_elements()[1] = REAL(fma(s, float(hi), b));
            simdgroup_multiply_accumulate(acc[c], A, B, acc[c]);
        }
    }
}
for (uint c = 0; c < CH; c++) {
    float2 c2 = float2(acc[c].thread_elements()[0], acc[c].thread_elements()[1]);
    if (SPLIT > 1) {
        threadgroup float2 parts[SPLIT][32];
        parts[simd][lane] = c2;
        threadgroup_barrier(mem_flags::mem_threadgroup);
        if (simd == 0)
            for (uint s2 = 1; s2 < SPLIT; s2++)
                c2 += parts[s2][lane];
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    if (simd == 0) {
        out[(tile * 8 + fn) * N + n0 + c * 8 + fm] = REAL(c2.x);
        out[(tile * 8 + fn + 1) * N + n0 + c * 8 + fm] = REAL(c2.y);
    }
}
