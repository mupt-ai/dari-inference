// Fused bottleneck squash (silu(low / 4)) + per-row int8 rounding (padded for matmul2d) +
// stream injection (2 * sigmoid(rest / 4)) for one prompt mix. One thread per channel of D
// (100% coalesced bfloat16 loads and int8 stores).
constexpr uint SG = THREADS / 32;
uint r = threadgroup_position_in_grid.y;
uint t = thread_position_in_threadgroup.x;
uint count = rows[0];
if (r >= count) {
    for (uint c = t; c < D; c += THREADS)
        q[r * D + c] = int8_t(0);
    if (t == 0)
        scale[r] = 0.0f;
    return;
}
const device bfloat16_t *lp = low + r * W;
float most = 0.0f;
float v0 = 0.0f;
if (D == THREADS) {
    float z = float(lp[t]) * 0.25f;
    v0 = z / (1.0f + exp(-z));
    most = abs(v0);
} else {
    for (uint c = t; c < D; c += THREADS) {
        float z = float(lp[c]) * 0.25f;
        most = max(most, abs(z / (1.0f + exp(-z))));
    }
}
most = simd_max(most);
threadgroup float partial[SG];
if (thread_index_in_simdgroup == 0)
    partial[simdgroup_index_in_threadgroup] = most;
threadgroup_barrier(mem_flags::mem_threadgroup);
float rmax = 0.0f;
#pragma unroll
for (uint s = 0; s < SG; s++)
    rmax = max(rmax, partial[s]);
float step = rmax > 0 ? rmax / 127.0f : 1.0f;
float inv_step = 1.0f / step;
if (D == THREADS) {
    q[r * D + t] = int8_t(rint(v0 * inv_step));
} else {
    for (uint c = t; c < D; c += THREADS) {
        float z = float(lp[c]) * 0.25f;
        float v = z / (1.0f + exp(-z));
        q[r * D + c] = int8_t(rint(v * inv_step));
    }
}
if (t == 0)
    scale[r] = step;
if (HAS_INJECT && t < STREAMS) {
    float iv = float(lp[D + t]) * 0.25f;
    inject[r * STREAMS + t] = 2.0f / (1.0f + exp(-iv));
}
