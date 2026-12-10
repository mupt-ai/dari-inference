// The router's logits for a few rows: every expert's, and after them the shared expert's gate.
// A simdgroup owns one expert's weight row and reads it once for all R rows, with each lane taking
// a contiguous slice of inputs so every row's sum is in the same order regardless of R.
constexpr uint PER = K / 32;
uint n = thread_position_in_grid.x / 32;
uint lane = thread_index_in_simdgroup;
float4 sum[R];
for (uint r = 0; r < R; r++)
    sum[r] = 0;
const device float4 *wr = (const device float4 *)(w + n * K + lane * PER);
for (uint i = 0; i < PER / 4; i++) {
    float4 wv = wr[i];
    for (uint r = 0; r < R; r++) {
        float4 xv = *(const device float4 *)(x + r * K + lane * PER + i * 4);
        sum[r] += xv * wv;
    }
}
for (uint r = 0; r < R; r++) {
    float total = simd_sum(sum[r].x + sum[r].y + sum[r].z + sum[r].w);
    if (lane == 0)
        logits[r * N + n] = total;
}
