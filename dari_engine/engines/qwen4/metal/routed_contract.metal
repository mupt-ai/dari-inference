// A row's routes through their experts' down matrices, mixed by the routing weights:
// out[row] = sum over its S routes of coeff * (down y). Same layout as routed_expand. A simdgroup
// owns ROWS output channels of one row; lane l takes inputs PER l .. PER (l + 1) of every weight
// row (whole words of one group), so the 32 lanes read each row's bytes contiguously. A route to
// expert E is the shared expert, whose down matrix is `own`.
constexpr uint PER = K / 32, WORDS = PER / 8;
static_assert(K % 256 == 0 && 64 % PER == 0, "a lane's inputs are whole words of one group");
uint first = thread_position_in_grid.x / 32 * ROWS, r = thread_position_in_grid.y;
uint lane = thread_index_in_simdgroup;
float acc[ROWS];
for (uint q = 0; q < ROWS; q++)
    acc[q] = 0;
for (uint s = 0; s < S; s++) {
    uint route = r * S + s, e = experts[route];
    bool shared = e >= E;
    const device float4 *yr = (const device float4 *)(y + route * K + lane * PER);
    float4 v[PER / 4];
    float ys = 0;
#pragma unroll
    for (uint i = 0; i < PER / 4; i++) {
        v[i] = yr[i];
        ys += v[i].x + v[i].y + v[i].z + v[i].w;
    }
    float c = coeff[route];
    for (uint q = 0; q < ROWS; q++) {
        uint row = (shared ? 0 : e * N) + first + q;
        const device uint *wd = (const device uint *)((shared ? own : down) + row * (K / 8)) + lane * WORDS;
        float d = 0;
#pragma unroll
        for (uint w = 0; w < WORDS; w++) {
            uint a = wd[w];
            d += dot(float4(a & 15, (a >> 4) & 15, (a >> 8) & 15, (a >> 12) & 15), v[2 * w]) +
                 dot(float4((a >> 16) & 15, (a >> 20) & 15, (a >> 24) & 15, a >> 28), v[2 * w + 1]);
        }
        uint at = row * (K / 64) + lane * PER / 64;
        acc[q] += c * (shared ? float(own_scales[at]) * d + float(own_biases[at]) * ys
                              : float(down_scales[at]) * d + float(down_biases[at]) * ys);
    }
}
for (uint q = 0; q < ROWS; q++) {
    float total = simd_sum(acc[q]);
    if (lane == 0)
        out[r * N + first + q] = total;
}
