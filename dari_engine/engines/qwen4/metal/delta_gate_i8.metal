// A DeltaNet prompt chain's gated output, RMS-normalized per value head and rounded directly to
// 8-bit integers (`q` [padded, VH * VD], `scale` [padded]) for the output projection's integer
// product on M5 GPUs. One threadgroup of H_STEP * VD threads per row, only two barriers total.
constexpr uint SG_H = VD / 32;
constexpr uint H_STEP = THREADS / VD;
constexpr uint ITERS = VH / H_STEP;
constexpr uint SG_ALL = THREADS / 32;
uint r = threadgroup_position_in_grid.y;
uint tid = thread_position_in_threadgroup.x;
uint h_local = tid / VD, d = tid % VD, sg = tid >> 5, sg_in_h = sg % SG_H;
uint count = rows[0];
if (r >= count) {
    #pragma unroll
    for (uint p = 0; p < ITERS; p++) {
        uint head = p * H_STEP + h_local;
        q[(r * VH + head) * VD + d] = int8_t(0);
    }
    if (tid == 0)
        scale[r] = 0.0f;
    return;
}
float v[ITERS];
threadgroup float partial[ITERS][H_STEP][SG_H];
#pragma unroll
for (uint p = 0; p < ITERS; p++) {
    uint head = p * H_STEP + h_local;
    uint idx = head * VD + d;
    float val = float(out[r * VH * VD + idx]);
    v[p] = val;
    float sq = simd_sum(val * val);
    if (thread_index_in_simdgroup == 0)
        partial[p][h_local][sg_in_h] = sq;
}
threadgroup_barrier(mem_flags::mem_threadgroup);
float nw = norm[d];
float most = 0.0f;
#pragma unroll
for (uint p = 0; p < ITERS; p++) {
    float hsq = 0.0f;
    #pragma unroll
    for (uint i = 0; i < SG_H; i++)
        hsq += partial[p][h_local][i];
    uint head = p * H_STEP + h_local;
    uint idx = head * VD + d;
    float z = float(read[r * WIDTH + Z + idx]);
    float g = v[p] * rsqrt(hsq / float(VD) + 1e-6f) * nw / (1.0f + exp(-z));
    v[p] = g;
    most = max(most, abs(g));
}
most = simd_max(most);
threadgroup float r_part[SG_ALL];
if (thread_index_in_simdgroup == 0)
    r_part[sg] = most;
threadgroup_barrier(mem_flags::mem_threadgroup);
float rmax = 0.0f;
#pragma unroll
for (uint i = 0; i < SG_ALL; i++)
    rmax = max(rmax, r_part[i]);
float step = rmax > 0.0f ? rmax / 127.0f : 1.0f;
float inv_step = 1.0f / step;
#pragma unroll
for (uint p = 0; p < ITERS; p++) {
    uint head = p * H_STEP + h_local;
    q[(r * VH + head) * VD + d] = int8_t(rint(v[p] * inv_step));
}
if (tid == 0)
    scale[r] = step;
