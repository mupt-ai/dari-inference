// The vector a layer reads from the streams of a prompt chunk: the mean over the streams of
// each normalized stream times the sigmoid of its gate. One thread per channel of one row
// (100% coalesced bfloat16 loads and stores).
uint i = thread_position_in_grid.x, r = thread_position_in_grid.y;
float acc = 0.0f;
#pragma unroll
for (uint s = 0; s < STREAMS; s++) {
    uint at = (r * STREAMS + s) * H + i;
    acc += float(n[at]) / (1.0f + exp(-float(gate[at])));
}
mixed[r * H + i] = bfloat16_t(acc * (1.0f / float(STREAMS)));
