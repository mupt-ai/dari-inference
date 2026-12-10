// Fused attention output transpose ([1, NH, R, HD] -> [R, NH * HD]), sigmoid gate, and per-row
// 8-bit integer rounding (`q` [padded, NH * HD], `scale` [padded]) for o_proj on M5 GPUs.
// When WIDTH > 0, `gate` is the raw input projection `read` [R, WIDTH] and each head's gate
// lies at `(h * 2 + 1) * HD + d`, avoiding copying the strided gate slice.
constexpr uint SG = HD / 32;
uint r = threadgroup_position_in_grid.y;
uint d = thread_position_in_threadgroup.x;
uint sg = d >> 5;
uint count = rows[0];
if (r >= count) {
    #pragma unroll
    for (uint h = 0; h < NH; h++)
        q[(r * NH + h) * HD + d] = int8_t(0);
    if (d == 0)
        scale[r] = 0.0f;
    return;
}
float v[NH];
float most = 0.0f;
#pragma unroll
for (uint h = 0; h < NH; h++) {
    float o = float(out[(h * count + r) * HD + d]);
    uint g_at = WIDTH ? (r * WIDTH + (h * 2 + 1) * HD + d) : ((r * NH + h) * HD + d);
    float g = float(gate[g_at]);
    float val = o / (1.0f + exp(-g));
    v[h] = val;
    most = max(most, abs(val));
}
most = simd_max(most);
threadgroup float r_part[SG];
if (thread_index_in_simdgroup == 0)
    r_part[sg] = most;
threadgroup_barrier(mem_flags::mem_threadgroup);
float rmax = 0.0f;
#pragma unroll
for (uint i = 0; i < SG; i++)
    rmax = max(rmax, r_part[i]);
float step = rmax > 0.0f ? rmax / 127.0f : 1.0f;
float inv_step = 1.0f / step;
#pragma unroll
for (uint h = 0; h < NH; h++)
    q[(r * NH + h) * HD + d] = int8_t(rint(v[h] * inv_step));
if (d == 0)
    scale[r] = step;
