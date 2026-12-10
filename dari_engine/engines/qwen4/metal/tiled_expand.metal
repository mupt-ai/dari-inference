// Prompt rows through the routed experts, tile by tile: a tile is eight routes (rows gathered into
// `xs`, sorted so that all eight use one expert), and a threadgroup computes silu(gate x) * up x
// for 8 * CH output channels of one tile, reading that expert's weight rows once for all eight
// routes. Same matrix-tile scheme as inkling/affine_rows.metal (out^T = W x^T, 4-bit weights,
// groups of 64 with a scale and a bias, low bits first): each lane takes 16 weight bytes of one
// channel per block of 128 inputs and feeds 16 matrix products, two values each, from the first
// and second half of its bytes; the sum does not depend on the order of inputs, so the same
// permutation is applied to x. A lane loads its inputs once for the CH groups of eight channels.
// Simdgroups of a threadgroup split the blocks and add their tiles at the end. The matrices hold
// REAL: float, or half for rows read in half precision.
constexpr uint P = 32, BLOCK = 128, BYTES = K / 2;
static_assert(K % BLOCK == 0, "inputs must fill whole blocks");
uint tile = threadgroup_position_in_grid.y;
uint e = tile_expert[tile];
if (e >= E)
    return;  // a tile past the last expert's: the whole threadgroup leaves together
uint lane = thread_index_in_simdgroup, simd = simdgroup_index_in_threadgroup;
uint qid = lane / 4, fm = (qid & 4) + (lane / 2) % 4, fn = (qid & 2) * 2 + (lane % 2) * 2;
uint n0 = threadgroup_position_in_grid.x * 8 * CH;
const device float *xs0 = x + source[tile * 8 + fn] * K;
const device float *xs1 = x + source[tile * 8 + fn + 1] * K;
simdgroup_matrix<REAL, 8, 8> ag[CH], au[CH];
for (uint c = 0; c < CH; c++) {
    ag[c] = make_filled_simdgroup_matrix<REAL, 8, 8>(REAL(0));
    au[c] = make_filled_simdgroup_matrix<REAL, 8, 8>(REAL(0));
}
for (uint kb = simd * BLOCK; kb < K; kb += SPLIT * BLOCK) {
    uint xk = kb + (fm / 2) * P + (fm % 2) * (P / 2);
    float xv[2][P / 2];
#pragma unroll
    for (uint i = 0; i < P / 2; i += 4) {
        float4 a = *(const device float4 *)(xs0 + xk + i), b = *(const device float4 *)(xs1 + xk + i);
        for (uint j = 0; j < 4; j++) {
            xv[0][i + j] = a[j];
            xv[1][i + j] = b[j];
        }
    }
    for (uint c = 0; c < CH; c++) {
        uint gch = e * STRIDE + n0 + c * 8 + fm;
        uint uch = gch + UP_OFF;
        uint4 pg = *(const device uint4 *)((const device uchar *)gate + gch * BYTES + (fn / 2) * 16 + kb / 2);
        uint4 pu = *(const device uint4 *)((const device uchar *)up + uch * BYTES + (fn / 2) * 16 + kb / 2);
        uint gg = (gch * K + kb + (fn / 2) * P) / 64;
        uint ug = (uch * K + kb + (fn / 2) * P) / 64;
        float sg = float(gate_scales[gg]), bg = float(gate_biases[gg]);
        float su = float(up_scales[ug]), bu = float(up_biases[ug]);
#pragma unroll
        for (uint t = 0; t < P / 2; t++) {
            uint lo = (pg[t / 8] >> (4 * (t % 8))) & 0xf, hi = (pg[2 + t / 8] >> (4 * (t % 8))) & 0xf;
            simdgroup_matrix<REAL, 8, 8> A, U, B;
            B.thread_elements()[0] = REAL(xv[0][t]);
            B.thread_elements()[1] = REAL(xv[1][t]);
            A.thread_elements()[0] = REAL(fma(sg, float(lo), bg));
            A.thread_elements()[1] = REAL(fma(sg, float(hi), bg));
            simdgroup_multiply_accumulate(ag[c], A, B, ag[c]);
            lo = (pu[t / 8] >> (4 * (t % 8))) & 0xf;
            hi = (pu[2 + t / 8] >> (4 * (t % 8))) & 0xf;
            U.thread_elements()[0] = REAL(fma(su, float(lo), bu));
            U.thread_elements()[1] = REAL(fma(su, float(hi), bu));
            simdgroup_multiply_accumulate(au[c], U, B, au[c]);
        }
    }
}
for (uint c = 0; c < CH; c++) {
    float2 g2 = float2(ag[c].thread_elements()[0], ag[c].thread_elements()[1]);
    float2 u2 = float2(au[c].thread_elements()[0], au[c].thread_elements()[1]);
    if (SPLIT > 1) {
        threadgroup float2 parts[2][SPLIT][32];
        parts[0][simd][lane] = g2;
        parts[1][simd][lane] = u2;
        threadgroup_barrier(mem_flags::mem_threadgroup);
        if (simd == 0)
            for (uint s = 1; s < SPLIT; s++) {
                g2 += parts[0][s][lane];
                u2 += parts[1][s][lane];
            }
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    if (simd == 0) {
        float2 y = g2 / (1 + exp(-g2)) * u2;
        out[(tile * 8 + fn) * N + n0 + c * 8 + fm] = REAL(y.x);
        out[(tile * 8 + fn + 1) * N + n0 + c * 8 + fm] = REAL(y.y);
    }
}
