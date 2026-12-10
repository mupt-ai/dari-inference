// The streams normalized to unit RMS and scaled by 1 + `norm`, written in float32 for 2..16-row
// tiled mixes. A threadgroup is one stream of one row (up to 256 threads); each thread owns
// VEC = PER / 4 strided coalesced float4 vectors.
constexpr uint NT = H / PER;
constexpr uint VEC = PER / 4;
constexpr uint H4 = H / 4;
constexpr uint SIMDS = (NT + 31) / 32;
uint stream = threadgroup_position_in_grid.x;
uint tid = thread_index_in_threadgroup;
uint r = threadgroup_position_in_grid.y;
uint h_off4 = (r * STREAMS + stream) * H4;
uint n_off4 = (NORM == H) ? 0 : (stream * H4);

const device float4 *hp = (const device float4 *)h + h_off4;
const device float4 *np = (const device float4 *)norm + n_off4;
device float4 *out_n = (device float4 *)n + h_off4;

float4 v[VEC];
float squares = 0;
#pragma unroll
for (uint k = 0; k < VEC; k++) {
    uint idx = tid + k * NT;
    v[k] = hp[idx];
    squares += dot(v[k], v[k]);
}
threadgroup float partial[SIMDS];
squares = simd_sum(squares);
if (thread_index_in_simdgroup == 0)
    partial[simdgroup_index_in_threadgroup] = squares;
threadgroup_barrier(mem_flags::mem_threadgroup);
squares = 0;
for (uint s = 0; s < SIMDS; s++)
    squares += partial[s];
float scale = rsqrt(squares / float(H) + 1e-6f);
#pragma unroll
for (uint k = 0; k < VEC; k++) {
    uint idx = tid + k * NT;
    out_n[idx] = v[k] * scale * (1.0f + np[idx]);
}
