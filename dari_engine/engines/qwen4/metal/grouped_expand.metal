// Expand one active expert (grid.y) once for all of its routes (see grouped_expand_helpers).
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
#define DISPATCH_EXP(GW, GS, GB, UW, US, UB)                                                       \
    do {                                                                                           \
        if constexpr (L <= 4) {                                                                    \
            switch (routes) {                                                                      \
                case 1:                                                                            \
                    expand_lanes<1, LANES, RPL, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB, routed,    \
                                                             row0, q, out);                        \
                    break;                                                                         \
                case 2:                                                                            \
                    if constexpr (L >= 2)                                                          \
                        expand_lanes<2, LANES, RPL, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB,        \
                                                                 routed, row0, q, out);            \
                    break;                                                                         \
                case 3:                                                                            \
                    if constexpr (L >= 3)                                                          \
                        expand_lanes<3, LANES, RPL, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB,        \
                                                                 routed, row0, q, out);            \
                    break;                                                                         \
                default:                                                                           \
                    if constexpr (L >= 4)                                                          \
                        expand_lanes<4, LANES, RPL, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB,        \
                                                                 routed, row0, q, out);            \
                    break;                                                                         \
            }                                                                                      \
        } else if (routes <= 4) {                                                                  \
            switch (routes) {                                                                      \
                case 1:                                                                            \
                    expand_lanes<1, LANES, RPL, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB, routed,    \
                                                             row0, q, out);                        \
                    break;                                                                         \
                case 2:                                                                            \
                    expand_lanes<2, LANES, RPL, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB, routed,    \
                                                             row0, q, out);                        \
                    break;                                                                         \
                case 3:                                                                            \
                    expand_lanes<3, LANES, RPL, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB, routed,    \
                                                             row0, q, out);                        \
                    break;                                                                         \
                default:                                                                           \
                    expand_lanes<4, LANES, RPL, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB, routed,    \
                                                             row0, q, out);                        \
                    break;                                                                         \
            }                                                                                      \
        } else if constexpr (L > 8) {                                                              \
            if (routes > 8)                                                                        \
                expand_mma<IN_T, 2, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB, routed, routes, n0,    \
                                                 lane, out);                                       \
            else                                                                                   \
                expand_mma<IN_T, 1, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB, routed, routes, n0,    \
                                                 lane, out);                                       \
        } else {                                                                                   \
            expand_mma<IN_T, 1, K, N, SLOTS>(x, GW, GS, GB, UW, US, UB, routed, routes, n0, lane,  \
                                             out);                                                 \
        }                                                                                          \
    } while (0)
if (e == E) {
    DISPATCH_EXP(own, own_scales, own_biases, own + N * (K / 8), own_scales + N * (K / 64),
                 own_biases + N * (K / 64));
} else {
    uint woff = e * STRIDE * (K / 8), goff = e * STRIDE * (K / 64);
    uint uwoff = woff + UP_OFF * (K / 8), ugoff = goff + UP_OFF * (K / 64);
    DISPATCH_EXP(gate + woff, gate_scales + goff, gate_biases + goff, up + uwoff,
                 up_scales + ugoff, up_biases + ugoff);
}
