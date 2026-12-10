// Contract one active expert (grid.y) once for all of its routes (see grouped_contract_helpers).
uint listed = threadgroup_position_in_grid.y;
uint e = active[listed];
if (e > E)
    return;
uint routes = counts[e];
if (routes == 0)
    return;
uint lane = thread_index_in_simdgroup, q = lane % LANES;
uint n0 = (threadgroup_position_in_grid.x * SIMDGROUPS + simdgroup_index_in_threadgroup) * 8;
uint row0 = n0 + (lane / LANES) * RPL;
auto routed = slots + e * L;
#define DISPATCH_CON(DW, DS, DB)                                                                   \
    do {                                                                                           \
        if constexpr (L <= 4) {                                                                    \
            switch (routes) {                                                                      \
                case 1:                                                                            \
                    contract_lanes<1, LANES, RPL, K, N>(y, DW, DS, DB, routed, coeff, row0, q,     \
                                                        out);                                      \
                    break;                                                                         \
                case 2:                                                                            \
                    if constexpr (L >= 2)                                                          \
                        contract_lanes<2, LANES, RPL, K, N>(y, DW, DS, DB, routed, coeff, row0, q, \
                                                            out);                                  \
                    break;                                                                         \
                case 3:                                                                            \
                    if constexpr (L >= 3)                                                          \
                        contract_lanes<3, LANES, RPL, K, N>(y, DW, DS, DB, routed, coeff, row0, q, \
                                                            out);                                  \
                    break;                                                                         \
                default:                                                                           \
                    if constexpr (L >= 4)                                                          \
                        contract_lanes<4, LANES, RPL, K, N>(y, DW, DS, DB, routed, coeff, row0, q, \
                                                            out);                                  \
                    break;                                                                         \
            }                                                                                      \
        } else if (routes <= 4) {                                                                  \
            switch (routes) {                                                                      \
                case 1:                                                                            \
                    contract_lanes<1, LANES, RPL, K, N>(y, DW, DS, DB, routed, coeff, row0, q,     \
                                                        out);                                      \
                    break;                                                                         \
                case 2:                                                                            \
                    contract_lanes<2, LANES, RPL, K, N>(y, DW, DS, DB, routed, coeff, row0, q,     \
                                                        out);                                      \
                    break;                                                                         \
                case 3:                                                                            \
                    contract_lanes<3, LANES, RPL, K, N>(y, DW, DS, DB, routed, coeff, row0, q,     \
                                                        out);                                      \
                    break;                                                                         \
                default:                                                                           \
                    contract_lanes<4, LANES, RPL, K, N>(y, DW, DS, DB, routed, coeff, row0, q,     \
                                                        out);                                      \
                    break;                                                                         \
            }                                                                                      \
        } else if constexpr (L > 8) {                                                              \
            if (routes > 8)                                                                        \
                contract_mma<IN_T, 2, K, N>(y, DW, DS, DB, routed, coeff, routes, n0, lane, out);  \
            else                                                                                   \
                contract_mma<IN_T, 1, K, N>(y, DW, DS, DB, routed, coeff, routes, n0, lane, out);  \
        } else {                                                                                   \
            contract_mma<IN_T, 1, K, N>(y, DW, DS, DB, routed, coeff, routes, n0, lane, out);      \
        }                                                                                          \
    } while (0)
if (e == E) {
    DISPATCH_CON(own, own_scales, own_biases);
} else {
    uint woff = e * N * (K / 8), goff = e * N * (K / 64);
    DISPATCH_CON(down + woff, down_scales + goff, down_biases + goff);
}
