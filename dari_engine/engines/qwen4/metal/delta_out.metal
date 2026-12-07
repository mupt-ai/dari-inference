// A Gated DeltaNet layer's output before its projection: each value head normalized to unit
// RMS, scaled by `norm` and gated by sigmoid(z). A thread owns one channel of one row and a
// threadgroup one head, whose length its simdgroups sum together.
uint i = thread_position_in_grid.x, r = thread_position_in_grid.y, at = r * VH * VD + i;
float v = out[at];
threadgroup float partial[(VD + 31) / 32];
float squares = simd_sum(v * v);
if (thread_index_in_simdgroup == 0)
    partial[simdgroup_index_in_threadgroup] = squares;
threadgroup_barrier(mem_flags::mem_threadgroup);
squares = 0;
for (uint s = 0; s < (VD + 31) / 32; s++)
    squares += partial[s];
gated[at] = v * rsqrt(squares / VD + 1e-6f) * norm[i % VD] / (1 + exp(-z[at]));
