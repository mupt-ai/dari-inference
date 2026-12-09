// The rows of a prompt chunk in 8-bit integers, each with one scale: its largest magnitude over
// 127. A threadgroup is one row; rows past `rows[0]` (padding to a whole tile) are zeros.
uint m = threadgroup_position_in_grid.y, t = thread_position_in_threadgroup.x;
bool real = m < rows[0];
float most = 0;
if (real)
    for (uint k = t; k < K; k += THREADS)
        most = max(most, abs(float(x[m * K + k])));
threadgroup float partial[THREADS / 32];
most = simd_max(most);
if (thread_index_in_simdgroup == 0)
    partial[simdgroup_index_in_threadgroup] = most;
threadgroup_barrier(mem_flags::mem_threadgroup);
most = 0;
for (uint s = 0; s < THREADS / 32; s++)
    most = max(most, partial[s]);
float step = most > 0 ? most / 127 : 1, inverse = 1 / step;
for (uint k = t; k < K; k += THREADS)
    q[m * K + k] = real ? int8_t(rint(float(x[m * K + k]) * inverse)) : int8_t(0);
if (t == 0)
    scale[m] = real ? step : 0;
