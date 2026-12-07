// R rows (two to four) times an affine-quantized matrix (MLX's layout: BITS-wide fields, lowest
// bits first, groups of 64 with a scale and a bias), reading the matrix once for all the rows;
// MLX reads it once a row. A simdgroup owns CH output channels and walks the inputs in blocks
// of 256: lane l takes inputs 8 l .. 8 l + 7 of each block, loads them once for every row and
// channel, and each weight field is unpacked once for the R rows. (Few inputs a lane: more would
// not fit its registers.)
// (MLX passes small inputs in another address space than large ones: no pointers to them here.)
constexpr uint MASK = (1u << BITS) - 1;
static_assert(K % 256 == 0, "the lanes of a simdgroup split each block of 256 inputs evenly");
uint first = thread_position_in_grid.x / 32 * CH, lane = thread_index_in_simdgroup;
float acc[CH][R];
for (uint c = 0; c < CH; c++)
    for (uint r = 0; r < R; r++)
        acc[c][r] = 0;
for (uint block = 0; block < K / 256; block++) {
    uint at = block * 256 + lane * 8;  // this lane's first input
    float4 lo[R], hi[R];
    float total[R];
    for (uint r = 0; r < R; r++) {
        uint a = r * K + at;
        lo[r] = float4(x[a], x[a + 1], x[a + 2], x[a + 3]);
        hi[r] = float4(x[a + 4], x[a + 5], x[a + 6], x[a + 7]);
        float4 both = lo[r] + hi[r];
        total[r] = both.x + both.y + both.z + both.w;
    }
    for (uint c = 0; c < CH; c++) {
        uint channel = min(first + c, uint(N - 1));
        uint word = channel * (K * BITS / 32) + at * BITS / 32;
        uint a = w[word], b = BITS == 8 ? w[word + 1] : a >> 16;
        float4 fa = float4(a & MASK, (a >> BITS) & MASK, (a >> (2 * BITS)) & MASK, (a >> (3 * BITS)) & MASK);
        float4 fb = float4(b & MASK, (b >> BITS) & MASK, (b >> (2 * BITS)) & MASK, (b >> (3 * BITS)) & MASK);
        uint group = channel * (K / 64) + at / 64;
        float scale = scales[group], bias = biases[group];
        for (uint r = 0; r < R; r++)
            acc[c][r] += scale * (dot(fa, lo[r]) + dot(fb, hi[r])) + bias * total[r];
    }
}
for (uint c = 0; c < CH; c++)
    for (uint r = 0; r < R; r++) {
        float sum = simd_sum(acc[c][r]);
        if (lane == 0 && first + c < N)
            out[r * N + first + c] = sum;
    }
