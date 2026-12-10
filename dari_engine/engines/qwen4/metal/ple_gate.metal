// Fused PLE stream gating and pre-conv RMS norm: given `kv` [R, (STREAMS + 1) * H] (first
// STREAMS * H raw keys, last H raw value), `h` [R, STREAMS * H], and the three RMS norm weights,
// computes value_s = sigmoid(sign(g) * sqrt(max(|g|, 1e-6))) * v with g = (rms(k_s) . rms(h_s))
// / sqrt(H), and normed_s = rms(value_s, norm_conv), in one launch.
// One threadgroup owns one stream of one row (up to 256 threads, coalesced float4 loads/stores).
constexpr uint NT = H / PER;
constexpr uint VEC = PER / 4;
constexpr uint H4 = H / 4;
constexpr uint SIMDS = (NT + 31) / 32;
uint stream = threadgroup_position_in_grid.x;
uint tid = thread_index_in_threadgroup;
uint r = threadgroup_position_in_grid.y;
uint simd = simdgroup_index_in_threadgroup;
bool first = thread_index_in_simdgroup == 0;

uint kv_row4 = r * (STREAMS + 1) * H4;
uint h_off4 = (r * STREAMS + stream) * H4;
uint nk_off4 = (NK == H) ? 0 : (stream * H4);
uint nq_off4 = (NQ == H) ? 0 : (stream * H4);
uint nc_off4 = (NC == H) ? 0 : (stream * H4);

const device float4 *kp = (const device float4 *)kv + kv_row4 + stream * H4;
const device float4 *vp = (const device float4 *)kv + kv_row4 + STREAMS * H4;
const device float4 *qp = (const device float4 *)h + h_off4;
const device float4 *nkp = (const device float4 *)norm_key + nk_off4;
const device float4 *nqp = (const device float4 *)norm_query + nq_off4;
const device float4 *ncp = (const device float4 *)norm_conv + nc_off4;
device float4 *val_out = (device float4 *)value + h_off4;
device float4 *norm_out = (device float4 *)normed + h_off4;

float4 kv_r[VEC], qv_r[VEC], vv_r[VEC];
float ksq = 0, qsq = 0, vsq = 0;
#pragma unroll
for (uint k = 0; k < VEC; k++) {
    uint idx = tid + k * NT;
    kv_r[k] = kp[idx];
    qv_r[k] = qp[idx];
    vv_r[k] = vp[idx];
    ksq += dot(kv_r[k], kv_r[k]);
    qsq += dot(qv_r[k], qv_r[k]);
    vsq += dot(vv_r[k], vv_r[k]);
}
threadgroup float pk[SIMDS], pq[SIMDS], pv[SIMDS];
ksq = simd_sum(ksq);
qsq = simd_sum(qsq);
vsq = simd_sum(vsq);
if (first) {
    pk[simd] = ksq;
    pq[simd] = qsq;
    pv[simd] = vsq;
}
threadgroup_barrier(mem_flags::mem_threadgroup);
ksq = qsq = vsq = 0;
for (uint s = 0; s < SIMDS; s++) {
    ksq += pk[s];
    qsq += pq[s];
    vsq += pv[s];
}
float k_sc = rsqrt(ksq / float(H) + 1e-6f);
float q_sc = rsqrt(qsq / float(H) + 1e-6f);
float kq = 0;
#pragma unroll
for (uint k = 0; k < VEC; k++) {
    uint idx = tid + k * NT;
    float4 kn = kv_r[k] * k_sc * (1.0f + nkp[idx]);
    float4 qn = qv_r[k] * q_sc * (1.0f + nqp[idx]);
    kq += dot(kn, qn);
}
threadgroup float pkq[SIMDS];
kq = simd_sum(kq);
if (first)
    pkq[simd] = kq;
threadgroup_barrier(mem_flags::mem_threadgroup);
kq = 0;
for (uint s = 0; s < SIMDS; s++)
    kq += pkq[s];

float g = kq * rsqrt(float(H));
float sg = (g > 0.0f ? 1.0f : (g < 0.0f ? -1.0f : 0.0f)) * sqrt(max(abs(g), 1e-6f));
float gate = 1.0f / (1.0f + exp(-sg));
float v_sc = rsqrt((gate * gate * vsq) / float(H) + 1e-6f);
#pragma unroll
for (uint k = 0; k < VEC; k++) {
    uint idx = tid + k * NT;
    float4 val = vv_r[k] * gate;
    val_out[idx] = val;
    norm_out[idx] = val * v_sc * (1.0f + ncp[idx]);
}
