// Split-K FlashDecoding over the union of 4-token blocks (and near tokens) across up to 16 rows.
// A threadgroup of 256 threads (8 simdgroups, one per Q head sharing a KV head) owns RM rows and
// one split: each thread loads one coalesced vector of K and one of V per 4-token block into
// threadgroup memory, then all 8 Q heads update online softmax (m, l, o) once per 4-token block
// for every row whose bit is set in the block's mask. When DENSE != 0, every committed block
// 0..done-1 is attended by all rows without reading blk_id/blk_mask.
constexpr uint PER = HD / 32;
static_assert(HD == 256 && GROUP == 4 && G == 8, "Qwen4 attention geometry");
uint split = threadgroup_position_in_grid.x;
uint kv = threadgroup_position_in_grid.y;
uint r0 = threadgroup_position_in_grid.z * RM;
uint simd = simdgroup_index_in_threadgroup;
uint lane = thread_index_in_simdgroup;
uint t = thread_position_in_threadgroup.x;
uint head = kv * G + simd;
uint stored = k_shape[2];
uint n_blks = DENSE ? dims[2] : num_blks[0];
uint done_toks = dims[2] * GROUP;
uint width = dims[3] + dims[5];
float scale = rsqrt(float(HD));

uint r_mask = 0;
float4 q0[RM], q1[RM], o0[RM], o1[RM];
float m[RM], l[RM];
for (uint i = 0; i < RM; i++) {
    uint r = r0 + i;
    if (r < R) {
        r_mask |= (1u << r);
        const device float4 *qp = (const device float4 *)(q + (r * NH + head) * HD + lane * PER);
        q0[i] = qp[0] * scale;
        q1[i] = qp[1] * scale;
    } else {
        q0[i] = q1[i] = 0;
    }
    o0[i] = o1[i] = 0;
    m[i] = -INFINITY;
    l[i] = 0.0f;
}

threadgroup float4 tk[GROUP * (HD / 4)];
threadgroup float4 tv[GROUP * (HD / 4)];
uint tok_in_blk = t / 64;
uint f4_in_tok = t % 64;
uint kv_base = kv * stored * HD;
uint all_rows = (1u << R) - 1u;
uint l0 = lane * 2, l1 = l0 + 1;

for (uint u = split; u < n_blks; u += SPLITS) {
    uint bmask = DENSE ? all_rows : blk_mask[u];
    if ((bmask & r_mask) == 0)
        continue;
    uint blk = DENSE ? u : blk_id[u];
    uint tok = blk * GROUP + tok_in_blk;
    uint koff = kv_base + tok * HD + f4_in_tok * 4;
    tk[t] = kv_load4(k + koff);
    tv[t] = kv_load4(v + koff);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    uint local_mask = (bmask >> r0) & ((1u << RM) - 1u);
    for (uint i = 0; i < RM; i++) {
        if (((local_mask >> i) & 1u) == 0)
            continue;
        float s0 = simd_sum(dot(q0[i], tk[0 * 64 + l0]) + dot(q1[i], tk[0 * 64 + l1]));
        float s1 = simd_sum(dot(q0[i], tk[1 * 64 + l0]) + dot(q1[i], tk[1 * 64 + l1]));
        float s2 = simd_sum(dot(q0[i], tk[2 * 64 + l0]) + dot(q1[i], tk[2 * 64 + l1]));
        float s3 = simd_sum(dot(q0[i], tk[3 * 64 + l0]) + dot(q1[i], tk[3 * 64 + l1]));
        float mn = max(m[i], max(max(s0, s1), max(s2, s3)));
        float alpha = exp(m[i] - mn);
        float p0 = exp(s0 - mn), p1 = exp(s1 - mn), p2 = exp(s2 - mn), p3 = exp(s3 - mn);
        l[i] = l[i] * alpha + p0 + p1 + p2 + p3;
        o0[i] = o0[i] * alpha
              + p0 * tv[0 * 64 + l0] + p1 * tv[1 * 64 + l0]
              + p2 * tv[2 * 64 + l0] + p3 * tv[3 * 64 + l0];
        o1[i] = o1[i] * alpha
              + p0 * tv[0 * 64 + l1] + p1 * tv[1 * 64 + l1]
              + p2 * tv[2 * 64 + l1] + p3 * tv[3 * 64 + l1];
        m[i] = mn;
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
}

if (split == 0) {
    for (uint j = 0; j < width; j++) {
        uint nmask = near_mask[j];
        if ((nmask & r_mask) == 0)
            continue;
        uint tok = done_toks + j;
        if (t < 64) {
            uint koff = kv_base + tok * HD + t * 4;
            tk[t] = kv_load4(k + koff);
            tv[t] = kv_load4(v + koff);
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
        float4 k0 = tk[l0], k1 = tk[l1];
        float4 v0 = tv[l0], v1 = tv[l1];
        uint local_mask = (nmask >> r0) & ((1u << RM) - 1u);
        for (uint i = 0; i < RM; i++) {
            if (((local_mask >> i) & 1u) == 0)
                continue;
            float s = simd_sum(dot(q0[i], k0) + dot(q1[i], k1));
            float mn = max(m[i], s);
            float alpha = exp(m[i] - mn);
            float p = exp(s - mn);
            l[i] = l[i] * alpha + p;
            o0[i] = o0[i] * alpha + p * v0;
            o1[i] = o1[i] * alpha + p * v1;
            m[i] = mn;
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
}

for (uint i = 0; i < RM; i++) {
    uint r = r0 + i;
    if (r >= R)
        break;
    uint ml_idx = (r * NH + head) * SPLITS + split;
    if (lane == 0) {
        pm[ml_idx] = m[i];
        pl[ml_idx] = l[i];
    }
    device float4 *op = (device float4 *)(po + ml_idx * HD + lane * PER);
    op[0] = o0[i];
    op[1] = o1[i];
}
