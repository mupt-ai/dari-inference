// Reading from the residual streams, first half: the normalized streams hn = h * inv * (1 + norm)
// times the low-rank `down` matrix and the `inject` matrix (MLX affine layout, 8 bits, groups of
// 64). A simdgroup owns one output for every row, reading its row of the matrix once: at each
// step its 32 lanes take 32 consecutive words (128 inputs, all of one stream). Channel c < D gives
// silu(down hn / 4), the gate's bottleneck; the STREAMS channels after it give
// 2 sigmoid(inject hn / 4), how much of the block's output each stream takes back. `inv` is each
// stream's inverse RMS: every simdgroup has the whole row in hand and sums the squares itself
// (a reduction of its own would cost as much as this kernel), and the first writes it out.
constexpr uint WIDTH = K / STREAMS, STEPS = WIDTH / 128;
static_assert(WIDTH % 128 == 0, "a step's inputs lie in one stream");
uint c = thread_position_in_grid.x / 32;
uint lane = thread_index_in_simdgroup;
bool gate = c < D;
uint row = gate ? c : c - D;
const device uint *w = (gate ? down : inject) + row * (K / 4);
auto scales = gate ? down_scales : inject_scales;
auto biases = gate ? down_biases : inject_biases;
float acc[ROWS][STREAMS], squares[ROWS][STREAMS];
for (uint s = 0; s < STREAMS; s++) {
    for (uint r = 0; r < ROWS; r++)
        acc[r][s] = squares[r][s] = 0;
    for (uint t = 0; t < STEPS; t++) {
        uint word = s * WIDTH / 4 + t * 32 + lane, k = word * 4;
        uint bits = w[word];
        uint at = row * (K / 64) + k / 64;
        float scale = float(scales[at]), bias = float(biases[at]);
        float4 q = float4(bits & 255, (bits >> 8) & 255, (bits >> 16) & 255, bits >> 24);
        float4 wq = (scale * q + bias) * (1 + *(const device float4 *)(norm + k));
        for (uint r = 0; r < ROWS; r++) {
            float4 raw = *(const device float4 *)(h + r * K + k);
            squares[r][s] += dot(raw, raw);
            acc[r][s] += dot(raw, wq);
        }
    }
}
for (uint r = 0; r < ROWS; r++) {
    float out = 0;
    for (uint s = 0; s < STREAMS; s++) {
        float rms = rsqrt(simd_sum(squares[r][s]) / WIDTH + 1e-6f);
        out += rms * simd_sum(acc[r][s]);
        if (lane == 0 && c == 0)
            inv[r * STREAMS + s] = rms;
    }
    out /= STREAMS;
    if (lane == 0) {
        if (gate)
            bottleneck[r * D + c] = out / (1 + exp(-out));
        else
            take[r * STREAMS + row] = 2 / (1 + exp(-out));
    }
}
