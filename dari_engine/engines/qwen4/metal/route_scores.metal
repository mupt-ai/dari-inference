// The router's logits for a few rows: every expert's, and after them the shared expert's gate.
// A simdgroup owns one logit of one row and its lanes split the inputs, so a row's sums are in
// the same order however many rows are routed together (a matrix product of several rows sums
// in another order than one of a single row, and the experts chosen could differ).
uint n = thread_position_in_grid.x / 32, row = thread_position_in_grid.y;
uint lane = thread_index_in_simdgroup;
float4 sum = 0;
for (uint i = lane * (K / 32); i < (lane + 1) * (K / 32); i += 4)
    sum += float4(x[row * K + i], x[row * K + i + 1], x[row * K + i + 2], x[row * K + i + 3]) *
           float4(w[n * K + i], w[n * K + i + 1], w[n * K + i + 2], w[n * K + i + 3]);
float total = simd_sum(sum.x + sum.y + sum.z + sum.w);
if (lane == 0)
    logits[row * N + n] = total;
