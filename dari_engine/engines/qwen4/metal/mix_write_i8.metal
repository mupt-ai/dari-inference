// What a layer wrote into the streams of a prompt chunk, the streams normalized and rounded to
// 8-bit integers for the next mix's integer product (`nq` [padded, STREAMS * H], `nscale`
// [padded]), and (when HAS_INJECT) the next layer's stream injection weights `next_inject`
// [rows, STREAMS] computed from the same in-register normalized streams.
constexpr uint VEC = H / 4;
constexpr uint ITER = VEC / TPS;
constexpr uint SG_S = TPS / 32;
constexpr uint SG_ALL = STREAMS * SG_S;
uint r = threadgroup_position_in_grid.y;
uint tid = thread_position_in_threadgroup.x;
uint s = tid / TPS, lane = tid % TPS, sg = tid >> 5, sg_in_s = sg % SG_S;
uint count = rows[0];
device char4 *qp = (device char4 *)(nq + (r * STREAMS + s) * H);
if (r >= count) {
    #pragma unroll
    for (uint p = 0; p < ITER; p++)
        qp[lane + p * TPS] = char4(0);
    if (tid == 0)
        nscale[r] = 0.0f;
    return;
}
float amount = inject[r * STREAMS + s];
const device float4 *hp = (const device float4 *)(h + (r * STREAMS + s) * H);
device float4 *op = (device float4 *)(out + (r * STREAMS + s) * H);
const device float4 *xpf = (const device float4 *)(x + r * H);
const device ushort4 *xpb = (const device ushort4 *)(x + r * H);
float4 v[ITER];
float sq = 0;
#pragma unroll
for (uint p = 0; p < ITER; p++) {
    uint idx = lane + p * TPS;
    float4 xf;
    if (X_BF16) {
        ushort4 xu = xpb[idx];
        xf = float4(
            float(as_type<bfloat16_t>(xu.x)),
            float(as_type<bfloat16_t>(xu.y)),
            float(as_type<bfloat16_t>(xu.z)),
            float(as_type<bfloat16_t>(xu.w))
        );
    } else {
        xf = xpf[idx];
    }
    v[p] = hp[idx] + xf * amount;
    op[idx] = v[p];
    sq += dot(v[p], v[p]);
}
sq = simd_sum(sq);
threadgroup float partial[STREAMS][SG_S];
if (thread_index_in_simdgroup == 0)
    partial[s][sg_in_s] = sq;
threadgroup_barrier(mem_flags::mem_threadgroup);
float stream_sq = 0;
#pragma unroll
for (uint i = 0; i < SG_S; i++)
    stream_sq += partial[s][i];
float inv_rms = rsqrt(stream_sq / float(H) + 1e-6f);
const device float4 *np = (const device float4 *)norm;
float most = 0;
#pragma unroll
for (uint p = 0; p < ITER; p++) {
    uint idx = lane + p * TPS;
    v[p] *= inv_rms * (1.0f + np[(s * VEC + idx) % (NORM / 4)]);
    float4 a = abs(v[p]);
    most = max(most, max(max(a.x, a.y), max(a.z, a.w)));
}
most = simd_max(most);
threadgroup float r_part[SG_ALL];
if (thread_index_in_simdgroup == 0)
    r_part[sg] = most;
threadgroup float inj_part[STREAMS][SG_ALL];
if (HAS_INJECT) {
    #pragma unroll
    for (uint o = 0; o < STREAMS; o++) {
        uint row_off = (o * STREAMS + s) * H;
        float acc = 0.0f;
        #pragma unroll
        for (uint p = 0; p < ITER; p++) {
            uint base = row_off + (lane + p * TPS) * 4;
            float4 iw = float4(
                float(inject_w[base]),
                float(inject_w[base + 1]),
                float(inject_w[base + 2]),
                float(inject_w[base + 3])
            );
            acc += dot(v[p], iw);
        }
        acc = simd_sum(acc);
        if (thread_index_in_simdgroup == 0)
            inj_part[o][sg] = acc;
    }
}
threadgroup_barrier(mem_flags::mem_threadgroup);
float rmax = 0;
#pragma unroll
for (uint i = 0; i < SG_ALL; i++)
    rmax = max(rmax, r_part[i]);
float step = rmax > 0 ? rmax / 127.0f : 1.0f;
float inv_step = 1.0f / step;
#pragma unroll
for (uint p = 0; p < ITER; p++)
    qp[lane + p * TPS] = char4(rint(v[p] * inv_step));
if (tid == 0)
    nscale[r] = step;
if (HAS_INJECT && tid < STREAMS) {
    float tot = 0.0f;
    #pragma unroll
    for (uint i = 0; i < SG_ALL; i++)
        tot += inj_part[tid][i];
    next_inject[r * STREAMS + tid] = 2.0f / (1.0f + exp(-tot * 0.25f));
}
