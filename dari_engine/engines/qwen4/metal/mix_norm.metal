// The streams of a prompt chunk, normalized per stream to unit RMS and scaled by 1 + `norm`,
// written in half precision in one coalesced pass, plus (when HAS_INJECT) the stream injection
// weights `next_inject` [rows, STREAMS].
constexpr uint VEC = H / 4;
constexpr uint ITER = VEC / TPS;
constexpr uint SG_S = TPS / 32;
constexpr uint SG_ALL = STREAMS * SG_S;
uint r = threadgroup_position_in_grid.y;
uint tid = thread_position_in_threadgroup.x;
uint s = tid / TPS, lane = tid % TPS, sg = tid >> 5, sg_in_s = sg % SG_S;
const device float4 *hp = (const device float4 *)(h + (r * STREAMS + s) * H);
float4 v[ITER];
float sq = 0;
#pragma unroll
for (uint p = 0; p < ITER; p++) {
    uint idx = lane + p * TPS;
    v[p] = hp[idx];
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
device ushort4 *outn = (device ushort4 *)(n + (r * STREAMS + s) * H);
#pragma unroll
for (uint p = 0; p < ITER; p++) {
    uint idx = lane + p * TPS;
    v[p] *= inv_rms * (1.0f + np[(s * VEC + idx) % (NORM / 4)]);
    outn[idx] = ushort4(
        as_type<ushort>(bfloat16_t(v[p].x)),
        as_type<ushort>(bfloat16_t(v[p].y)),
        as_type<ushort>(bfloat16_t(v[p].z)),
        as_type<ushort>(bfloat16_t(v[p].w))
    );
}
if (HAS_INJECT) {
    threadgroup float inj_part[STREAMS][SG_ALL];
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
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (tid < STREAMS) {
        float tot = 0.0f;
        #pragma unroll
        for (uint i = 0; i < SG_ALL; i++)
            tot += inj_part[tid][i];
        next_inject[r * STREAMS + tid] = 2.0f / (1.0f + exp(-tot * 0.25f));
    }
}
