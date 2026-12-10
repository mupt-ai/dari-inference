// out = (q w') * scale * w_scale for 8-bit integer rows q [padded rows, K] and an 8-bit integer
// matrix w [padded N, K], each row with its scale: the integer product on the matrix units in
// BM x BN tiles, one tile a threadgroup, then scaled into the output using threadgroup-cached scales.
using namespace mpp;
using namespace mpp::tensor_ops;
uint n0 = threadgroup_position_in_grid.x * BN, m0 = threadgroup_position_in_grid.y * BM;
uint tid = thread_position_in_threadgroup.x;
uint count = rows[0];
threadgroup float sm[BM];
threadgroup float sn[BN];
for (uint i = tid; i < BM; i += SG * 32)
    sm[i] = (m0 + i < count) ? scale[m0 + i] : 0.0f;
for (uint i = tid; i < BN; i += SG * 32)
    sn[i] = (n0 + i < N) ? w_scale[n0 + i] : 0.0f;
constexpr auto desc = matmul2d_descriptor(BM, BN, K, false, true, true);
matmul2d<desc, execution_simdgroups<SG>> op;
auto a = tensor(const_cast<device int8_t *>(q) + m0 * K, extents<int, K, BM>{}, array<int, 2>{1, K});
auto b = tensor(const_cast<device int8_t *>(w) + n0 * K, extents<int, K, BN>{}, array<int, 2>{1, K});
auto acc = op.template get_destination_cooperative_tensor<decltype(a), decltype(b), int>();
op.run(a, b, acc);
threadgroup_barrier(mem_flags::mem_threadgroup);
#pragma unroll
for (uint16_t i = 0; i < acc.get_capacity(); ++i) {
    if (!acc.is_valid_element(i))
        continue;
    auto at = acc.get_multidimensional_index(i);
    uint dn = at[0], dm = at[1];
    uint n = n0 + dn, m = m0 + dm;
    if (m < count && n < N)
        out[m * N + n] = T(float(acc[i]) * sm[dm] * sn[dn]);
}
