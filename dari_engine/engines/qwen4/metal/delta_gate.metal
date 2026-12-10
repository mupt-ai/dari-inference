// A chain's output before its projection, as delta_out.metal makes it, from `out` as
// `gated_delta_update` leaves it [1, R, VH, VD] and the gate where the input projection left it
// (`read`, from channel Z of WIDTH), written in the projection's precision (HALF is its type).
uint R = rows[0];  // not a constant: a chunk may have any number of rows
uint i = thread_position_in_grid.x, r = thread_position_in_grid.y, d = i % VD;
float v = float(out[r * VH * VD + i]);
threadgroup float partial[(VD + 31) / 32];
float squares = simd_sum(v * v);
if (thread_index_in_simdgroup == 0)
    partial[simdgroup_index_in_threadgroup] = squares;
threadgroup_barrier(mem_flags::mem_threadgroup);
squares = 0;
for (uint s = 0; s < (VD + 31) / 32; s++)
    squares += partial[s];
float z = float(read[r * WIDTH + Z + i]);
gated[r * VH * VD + i] = HALF(v * rsqrt(squares / VD + 1e-6f) * norm[d] / (1 + exp(-z)));
