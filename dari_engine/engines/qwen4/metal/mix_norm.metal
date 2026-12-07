// The streams of a prompt chunk, each normalized to unit RMS and scaled by 1 + `norm`, written
// in half precision for the products that read them. A threadgroup is one stream of one row,
// whose squares its simdgroups sum together; a thread owns PER of its channels.
constexpr uint GROUP = H / PER;
uint t = thread_position_in_grid.x, r = thread_position_in_grid.y;
uint channel = t * PER, at = r * STREAMS * H + channel;
float v[PER], squares = 0;
#pragma unroll
for (uint p = 0; p < PER; p++) {
    v[p] = h[at + p];
    squares += v[p] * v[p];
}
threadgroup float partial[(GROUP + 31) / 32];
squares = simd_sum(squares);
if (thread_index_in_simdgroup == 0)
    partial[simdgroup_index_in_threadgroup] = squares;
threadgroup_barrier(mem_flags::mem_threadgroup);
squares = 0;
for (uint s = 0; s < (GROUP + 31) / 32; s++)
    squares += partial[s];
float scale = rsqrt(squares / H + 1e-6f);
#pragma unroll
for (uint p = 0; p < PER; p++)
    n[at + p] = bfloat16_t(v[p] * scale * (1 + norm[(channel + p) % NORM]));
