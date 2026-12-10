// Fused int8 up-projection and stream blend for a prompt chunk on M5 GPUs: multiplies
// `low_q` [padded, K] by each stream's slice of `up_w` [STREAMS * H, K] in BM x BN tiles,
// stages the exact float gate in threadgroup memory, and accumulates `nq * sigmoid(gate)`
// across all STREAMS with coalesced char4 reads and ushort4 bfloat16 output stores,
// avoiding materializing the [rows, STREAMS * H] gate tensor in device memory.
using namespace mpp;
using namespace mpp::tensor_ops;
uint c0 = threadgroup_position_in_grid.x * BN;
uint m0 = threadgroup_position_in_grid.y * BM;
uint tid = thread_position_in_threadgroup.x;
constexpr uint NT = SG * 32;
constexpr uint VEC = BN / 4;
uint count = rows[0];
threadgroup float sm[BM];
threadgroup float sn[BN];
threadgroup float acc_sum[BM * BN];
threadgroup float g_buf[BM * BN];
for (uint i = tid; i < BM; i += NT)
    sm[i] = (m0 + i < count) ? low_s[m0 + i] : 0.0f;
for (uint i = tid; i < BN; i += NT)
    sn[i] = up_ws[c0 + i];
for (uint i = tid; i < BM * BN; i += NT)
    acc_sum[i] = 0.0f;
threadgroup_barrier(mem_flags::mem_threadgroup);

constexpr auto desc = matmul2d_descriptor(BM, BN, K, false, true, true);
matmul2d<desc, execution_simdgroups<SG>> op;
auto a = tensor(const_cast<device int8_t *>(low_q) + m0 * K, extents<int, K, BM>{}, array<int, 2>{1, K});

for (uint s = 0; s < STREAMS; ++s) {
    uint n0 = s * H + c0;
    auto b = tensor(const_cast<device int8_t *>(up_w) + n0 * K, extents<int, K, BN>{}, array<int, 2>{1, K});
    auto acc = op.template get_destination_cooperative_tensor<decltype(a), decltype(b), int>();
    op.run(a, b, acc);
    #pragma unroll
    for (uint16_t i = 0; i < acc.get_capacity(); ++i) {
        if (!acc.is_valid_element(i))
            continue;
        auto at = acc.get_multidimensional_index(i);
        uint dc = at[0], dm = at[1];
        g_buf[dm * BN + dc] = float(acc[i]) * sm[dm] * sn[dc];
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (uint idx = tid; idx < BM * VEC; idx += NT) {
        uint dm = idx / VEC;
        uint vc = idx % VEC;
        uint m = m0 + dm;
        if (m < count) {
            uint at_nq = (m * STREAMS + s) * H + c0 + vc * 4;
            char4 nv = *(const device char4 *)(nq + at_nq);
            float4 fg = *(const threadgroup float4 *)(g_buf + dm * BN + vc * 4);
            float4 sig = 1.0f / (1.0f + exp(-fg));
            float4 cur = *(threadgroup float4 *)(acc_sum + dm * BN + vc * 4);
            *(threadgroup float4 *)(acc_sum + dm * BN + vc * 4) = cur + float4(nv) * sig;
        }
    }
    if (s + 1 < STREAMS) {
        for (uint i = tid; i < BN; i += NT)
            sn[i] = up_ws[(s + 1) * H + c0 + i];
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
}

for (uint idx = tid; idx < BM * VEC; idx += NT) {
    uint dm = idx / VEC;
    uint vc = idx % VEC;
    uint m = m0 + dm;
    if (m < count) {
        float sc = nscale[m] / float(STREAMS);
        float4 v = *(threadgroup float4 *)(acc_sum + dm * BN + vc * 4) * sc;
        *(device ushort4 *)(mixed + m * H + c0 + vc * 4) = ushort4(
            as_type<ushort>(bfloat16_t(v.x)),
            as_type<ushort>(bfloat16_t(v.y)),
            as_type<ushort>(bfloat16_t(v.z)),
            as_type<ushort>(bfloat16_t(v.w))
        );
    }
}
