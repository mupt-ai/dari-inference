// Reading from the residual streams, second half: mixed = mean over streams of
// sigmoid(up bottleneck) * hn, with `up` in MLX affine layout, 8 bits, groups of 64. A thread
// owns one channel of one row and reads that channel's row of `up` for each stream.
uint j = thread_position_in_grid.x, r = thread_position_in_grid.y;
float acc = 0;
for (uint s = 0; s < STREAMS; s++) {
    uint ch = s * H + j;
    const device uint *w = up + ch * (D / 4);
    float d = 0;
    for (uint g = 0; g < D / 64; g++) {
        float4 sq = 0, sx = 0;
#pragma unroll
        for (uint i = 0; i < 16; i++) {
            uint at = g * 64 + i * 4, word = w[at / 4];
            float4 v = float4(bottleneck[r * D + at], bottleneck[r * D + at + 1],
                              bottleneck[r * D + at + 2], bottleneck[r * D + at + 3]);
            sq += float4(word & 255, (word >> 8) & 255, (word >> 16) & 255, word >> 24) * v;
            sx += v;
        }
        uint at = ch * (D / 64) + g;
        d += float(up_scales[at]) * (sq.x + sq.y + sq.z + sq.w) +
             float(up_biases[at]) * (sx.x + sx.y + sx.z + sx.w);
    }
    acc += h[r * STREAMS * H + ch] * inv[r * STREAMS + s] * (1 + norm[ch]) / (1 + exp(-d));
}
mixed[r * H + j] = acc / STREAMS;
