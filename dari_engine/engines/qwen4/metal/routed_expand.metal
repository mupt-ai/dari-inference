// One route (a row and one of its experts) through that expert's gate and up matrices:
// out = silu(gate x) * (up x). MLX affine layout, 4 bits, groups of 64 values with a scale and a
// bias each. A simdgroup owns ROWS output channels of one route and walks the inputs in blocks of
// 512: lane l takes inputs 16 l .. 16 l + 15 of each block (two words of every weight row), so the
// 32 lanes read a row's block contiguously, and loads them once for all the rows. Few inputs a
// lane keep its registers few and the GPU full of simdgroups. A route to expert E is the shared
// expert, whose gate and up matrices are the rows of `own` (N of each, the gates first).
constexpr uint GROUPS = K / 64;
static_assert(K % 512 == 0, "the lanes of a simdgroup split each block of 512 inputs evenly");
uint first = thread_position_in_grid.x / 32 * ROWS, route = thread_position_in_grid.y;
uint lane = thread_index_in_simdgroup;
uint e = experts[route];
bool shared = e >= E;
const device float4 *xr = (const device float4 *)(x + (route / S) * K);
float dg[ROWS], du[ROWS];
for (uint q = 0; q < ROWS; q++)
    dg[q] = du[q] = 0;
for (uint block = 0; block < K / 512; block++) {
    uint at = block * 512 + lane * 16;  // first input of this lane
    float4 v[4];
    float xs = 0;
#pragma unroll
    for (uint i = 0; i < 4; i++) {
        v[i] = xr[at / 4 + i];
        xs += v[i].x + v[i].y + v[i].z + v[i].w;
    }
    for (uint q = 0; q < ROWS; q++) {
        uint row = (shared ? 0 : e * STRIDE) + first + q;
        uint uprow = row + (shared ? N : UP_OFF);
        // Word w holds inputs 8 w .. 8 w + 7, lowest bits first.
        uint2 a = *(const device uint2 *)((shared ? own : gate) + row * (K / 8) + at / 8);
        uint2 b = *(const device uint2 *)((shared ? own : up) + uprow * (K / 8) + at / 8);
        float sg = 0, su = 0;
#pragma unroll
        for (uint w = 0; w < 2; w++) {
            sg += dot(float4(a[w] & 15, (a[w] >> 4) & 15, (a[w] >> 8) & 15, (a[w] >> 12) & 15), v[2 * w]) +
                  dot(float4((a[w] >> 16) & 15, (a[w] >> 20) & 15, (a[w] >> 24) & 15, a[w] >> 28), v[2 * w + 1]);
            su += dot(float4(b[w] & 15, (b[w] >> 4) & 15, (b[w] >> 8) & 15, (b[w] >> 12) & 15), v[2 * w]) +
                  dot(float4((b[w] >> 16) & 15, (b[w] >> 20) & 15, (b[w] >> 24) & 15, b[w] >> 28), v[2 * w + 1]);
        }
        uint group = row * GROUPS + at / 64, other = uprow * GROUPS + at / 64;
        dg[q] += shared ? float(own_scales[group]) * sg + float(own_biases[group]) * xs
                        : float(gate_scales[group]) * sg + float(gate_biases[group]) * xs;
        du[q] += shared ? float(own_scales[other]) * su + float(own_biases[other]) * xs
                        : float(up_scales[other]) * su + float(up_biases[other]) * xs;
    }
}
for (uint q = 0; q < ROWS; q++) {
    float g = simd_sum(dg[q]), u = simd_sum(du[q]);
    if (lane == 0)
        out[route * N + first + q] = g / (1 + exp(-g)) * u;
}
