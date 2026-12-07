// Reading from the residual streams, first half: the normalized streams hn = h * inv * (1 + norm)
// times the low-rank `down` matrix and the `inject` matrix (MLX affine layout, 8 bits, groups of
// 64). A simdgroup owns one output of one row and its 32 lanes split the inputs: channel c < D
// gives silu(down hn / 4), the gate's bottleneck; the STREAMS channels after it give
// 2 sigmoid(inject hn / 4), how much of the block's output each stream takes back. `inv` is each
// stream's inverse RMS: every simdgroup has the whole row in hand and sums the squares itself
// (a reduction of its own would cost as much as this kernel), and the first writes it out.
constexpr uint GROUPS = K / 64, EACH = GROUPS / 32;
static_assert(GROUPS % 32 == 0, "the lanes of a simdgroup split the groups evenly");
uint c = thread_position_in_grid.x / 32, r = thread_position_in_grid.y;
uint lane = thread_index_in_simdgroup;
bool gate = c < D;
uint row = gate ? c : c - D;
const device uint *w = (gate ? down : inject) + row * (K / 4);
static_assert(EACH * 64 * 32 == K && (K / STREAMS) % (EACH * 64) == 0, "a lane's inputs lie in one stream");
uint stream = lane * EACH * 64 / (K / STREAMS);
float acc = 0, squares = 0;
for (uint g = lane * EACH; g < (lane + 1) * EACH; g++) {
    float4 sq = 0, sx = 0;
#pragma unroll
    for (uint i = 0; i < 16; i++) {
        uint at = g * 64 + i * 4, word = w[at / 4];
        float4 raw = float4(h[r * K + at], h[r * K + at + 1], h[r * K + at + 2], h[r * K + at + 3]);
        float4 v = raw * (1 + float4(norm[at], norm[at + 1], norm[at + 2], norm[at + 3]));
        squares += dot(raw, raw);
        sq += float4(word & 255, (word >> 8) & 255, (word >> 16) & 255, word >> 24) * v;
        sx += v;
    }
    uint at = row * GROUPS + g;
    float scale = gate ? float(down_scales[at]) : float(inject_scales[at]);
    float bias = gate ? float(down_biases[at]) : float(inject_biases[at]);
    acc += scale * (sq.x + sq.y + sq.z + sq.w) + bias * (sx.x + sx.y + sx.z + sx.w);
}
float mine = 0;
for (uint s = 0; s < STREAMS; s++) {
    float rms = rsqrt(simd_sum(stream == s ? squares : 0.0f) / (K / STREAMS) + 1e-6f);
    if (stream == s)
        mine = rms;
    if (lane == 0 && c == 0)
        inv[r * STREAMS + s] = rms;
}
acc = simd_sum(acc * mine) / STREAMS;
if (lane != 0)
    return;
if (gate)
    bottleneck[r * D + c] = acc / (1 + exp(-acc));
else
    take[r * STREAMS + row] = 2 / (1 + exp(-acc));
