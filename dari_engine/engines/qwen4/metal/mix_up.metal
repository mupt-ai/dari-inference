// Reading from the residual streams, second half: mixed = mean over streams of
// sigmoid(up bottleneck) * hn, with `up` in MLX affine layout, 8 bits, groups of 64. A
// simdgroup owns one channel and reads that channel's row of `up` for each stream once, for
// every row: its 32 lanes split the D bottleneck inputs, eight each (a quarter of a group).
constexpr uint E = D / 32;
static_assert(E == 8, "a lane holds two words of each stream's row");
uint j = thread_position_in_grid.x / 32, lane = thread_index_in_simdgroup;
float4 lo[STREAMS], hi[STREAMS];
float scale[STREAMS], bias[STREAMS];
for (uint s = 0; s < STREAMS; s++) {
    uint ch = s * H + j;
    const device uint *w = up + ch * (D / 4) + lane * 2;
    uint a = w[0], b = w[1];
    lo[s] = float4(a & 255, (a >> 8) & 255, (a >> 16) & 255, a >> 24);
    hi[s] = float4(b & 255, (b >> 8) & 255, (b >> 16) & 255, b >> 24);
    uint at = ch * (D / 64) + lane * E / 64;
    scale[s] = float(up_scales[at]);
    bias[s] = float(up_biases[at]);
}
for (uint r = 0; r < ROWS; r++) {
    const device float *x = bottleneck + r * D + lane * E;
    float4 xl = float4(x[0], x[1], x[2], x[3]), xh = float4(x[4], x[5], x[6], x[7]);
    float sum = xl.x + xl.y + xl.z + xl.w + xh.x + xh.y + xh.z + xh.w;
    float acc = 0;
    for (uint s = 0; s < STREAMS; s++) {
        float d = simd_sum(scale[s] * (dot(lo[s], xl) + dot(hi[s], xh)) + bias[s] * sum);
        uint ch = s * H + j;
        acc += h[r * STREAMS * H + ch] * inv[r * STREAMS + s] * (1 + norm[ch]) / (1 + exp(-d));
    }
    if (lane == 0)
        mixed[r * H + j] = acc / STREAMS;
}
