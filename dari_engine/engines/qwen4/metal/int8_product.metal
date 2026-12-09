// out = (q w') * scale * w_scale for 8-bit integer rows q [padded rows, K] and an 8-bit integer
// matrix w [padded N, K], each row with its scale: the integer product on the matrix units in
// BM x BN tiles, one tile a threadgroup, then scaled into the output.
using namespace mpp;
using namespace mpp::tensor_ops;
uint n0 = threadgroup_position_in_grid.x * BN, m0 = threadgroup_position_in_grid.y * BM;
uint count = rows[0];
constexpr auto desc = matmul2d_descriptor(BM, BN, K, false, true, false);
matmul2d<desc, execution_simdgroups<SG>> op;
auto a = tensor(const_cast<device int8_t *>(q) + m0 * K, extents<int, K, BM>{}, array<int, 2>{1, K});
auto b = tensor(const_cast<device int8_t *>(w) + n0 * K, extents<int, K, BN>{}, array<int, 2>{1, K});
auto acc = op.template get_destination_cooperative_tensor<decltype(a), decltype(b), int>();
op.run(a, b, acc);
#pragma unroll
for (uint16_t i = 0; i < acc.get_capacity(); ++i) {
    if (!acc.is_valid_element(i))
        continue;
    auto at = acc.get_multidimensional_index(i);
    uint n = n0 + at[0], m = m0 + at[1];
    if (m < count && n < N)
        out[m * N + n] = T(float(acc[i]) * scale[m] * w_scale[n]);
}
