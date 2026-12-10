// A prompt chunk's rows from their routes' outputs, optionally adding the gated shared expert:
// `sorted` [routes, H] holds one output a route in the order the routes ran, `at` [R, SLOTS]
// where each row's routes lie in it, and a row is their sum by `weight` (+ shared_w * shared).
uint c = thread_position_in_grid.x, r = thread_position_in_grid.y;
float acc = HAS_SHARED ? shared_w[r] * float(shared[r * H + c]) : 0.0f;
#pragma unroll
for (uint s = 0; s < SLOTS; s++)
    acc += weight[r * SLOTS + s] * float(sorted[at[r * SLOTS + s] * H + c]);
out[r * H + c] = OUT(acc);
