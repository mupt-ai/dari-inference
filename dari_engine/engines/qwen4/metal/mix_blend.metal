// The vector a layer reads from the streams of a prompt chunk: the mean over the streams of
// each normalized stream times the sigmoid of its gate. A thread owns one channel of one row.
uint i = thread_position_in_grid.x, r = thread_position_in_grid.y;
float acc = 0;
#pragma unroll
for (uint s = 0; s < STREAMS; s++) {
    uint at = (r * STREAMS + s) * H + i;
    acc += float(n[at]) / (1 + exp(-float(gate[at])));
}
mixed[r * H + i] = bfloat16_t(acc / STREAMS);
