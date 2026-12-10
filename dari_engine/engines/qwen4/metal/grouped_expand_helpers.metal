// Grouped gate + up + SiLU for active experts across R rows, reading each active expert's 4-bit
// weights once for all rows that routed to it (including the shared expert E). Experts with 1..4
// routes use exact FP32 coalesced lane-group matvecs that reuse each unpacked 4-bit weight across
// all NR routes with zero wasted ALU; experts with 5..16 routes use 8x8 / 8x16 simdgroup tiles.
template <uint NR, uint LANES, uint RPL, uint K, uint N, uint SLOTS, typename SC_T, typename R_PTR>
METAL_FUNC void expand_lanes(
    const device float *x,
    const device uint *gw, const device SC_T *gs, const device SC_T *gb,
    const device uint *uw, const device SC_T *us, const device SC_T *ub,
    R_PTR routed, uint row0, uint q, device float *out) {
    constexpr uint WORDS = K / 8, GROUPS = K / 64, STEP = LANES * 4;
    uint src[NR];
    for (uint r = 0; r < NR; r++)
        src[r] = (routed[r] / SLOTS) * K;
    float dg[RPL][NR], du[RPL][NR];
    for (uint j = 0; j < RPL; j++)
        for (uint r = 0; r < NR; r++)
            dg[j][r] = du[j][r] = 0.0f;
    for (uint w0 = q * 4; w0 < WORDS; w0 += STEP) {
        uint k0 = w0 * 8, grp = k0 / 64;
        uint4 pg[RPL], pu[RPL];
        float sg[RPL], bg[RPL], su[RPL], bu[RPL];
        for (uint j = 0; j < RPL; j++) {
            uint ch = row0 + j;
            pg[j] = *(const device uint4 *)(gw + ch * WORDS + w0);
            pu[j] = *(const device uint4 *)(uw + ch * WORDS + w0);
            uint gi = ch * GROUPS + grp;
            sg[j] = float(gs[gi]); bg[j] = float(gb[gi]);
            su[j] = float(us[gi]); bu[j] = float(ub[gi]);
        }
        float ag[RPL][NR], au[RPL][NR];
        for (uint j = 0; j < RPL; j++)
            for (uint r = 0; r < NR; r++)
                ag[j][r] = au[j][r] = 0.0f;
        float xs[NR];
        for (uint r = 0; r < NR; r++)
            xs[r] = 0.0f;
#pragma unroll
        for (uint c = 0; c < 4; c++) {
            float4 xv0[NR], xv1[NR];
            for (uint r = 0; r < NR; r++) {
                const device float4 *xp = (const device float4 *)(x + src[r] + k0 + c * 8);
                xv0[r] = xp[0];
                xv1[r] = xp[1];
                float4 s = xv0[r] + xv1[r];
                xs[r] += s.x + s.y + s.z + s.w;
            }
            for (uint j = 0; j < RPL; j++) {
                uint wg = pg[j][c], wu = pu[j][c];
                float4 g0 = float4(wg & 15u, (wg >> 4) & 15u, (wg >> 8) & 15u, (wg >> 12) & 15u);
                float4 g1 = float4((wg >> 16) & 15u, (wg >> 20) & 15u, (wg >> 24) & 15u, wg >> 28);
                float4 u0 = float4(wu & 15u, (wu >> 4) & 15u, (wu >> 8) & 15u, (wu >> 12) & 15u);
                float4 u1 = float4((wu >> 16) & 15u, (wu >> 20) & 15u, (wu >> 24) & 15u, wu >> 28);
                for (uint r = 0; r < NR; r++) {
                    ag[j][r] += dot(g0, xv0[r]) + dot(g1, xv1[r]);
                    au[j][r] += dot(u0, xv0[r]) + dot(u1, xv1[r]);
                }
            }
        }
        for (uint j = 0; j < RPL; j++)
            for (uint r = 0; r < NR; r++) {
                dg[j][r] += sg[j] * ag[j][r] + bg[j] * xs[r];
                du[j][r] += su[j] * au[j][r] + bu[j] * xs[r];
            }
    }
    for (uint r = 0; r < NR; r++) {
        uint dest = routed[r];
        for (uint j = 0; j < RPL; j++) {
            float g = dg[j][r], u = du[j][r];
            for (uint o = LANES / 2; o > 0; o /= 2) {
                g += simd_shuffle_xor(g, o);
                u += simd_shuffle_xor(u, o);
            }
            if (q == 0)
                out[dest * N + row0 + j] = g / (1.0f + exp(-g)) * u;
        }
    }
}

template <typename IN_T, uint TILES, uint K, uint N, uint SLOTS, typename SC_T, typename R_PTR>
METAL_FUNC void expand_mma(
    const device float *x,
    const device uint *gw, const device SC_T *gs, const device SC_T *gb,
    const device uint *uw, const device SC_T *us, const device SC_T *ub,
    R_PTR routed, uint routes, uint n0, uint lane, device float *out) {
    constexpr uint P = 32, BLOCK = 128, BYTES = K / 2;
    uint qid = lane / 4, fm = (qid & 4) + (lane / 2) % 4, fn = (qid & 2) * 2 + (lane % 2) * 2;
    uint ch = n0 + fm;
    const device float *xs[TILES * 2];
    bool live[TILES * 2];
    uint dst[TILES * 2];
    for (uint tl = 0; tl < TILES; tl++) {
        uint i0 = tl * 8 + fn, i1 = i0 + 1;
        live[tl * 2] = i0 < routes;
        live[tl * 2 + 1] = i1 < routes;
        dst[tl * 2] = routed[min(i0, routes - 1)];
        dst[tl * 2 + 1] = routed[min(i1, routes - 1)];
        xs[tl * 2] = x + (dst[tl * 2] / SLOTS) * K;
        xs[tl * 2 + 1] = x + (dst[tl * 2 + 1] / SLOTS) * K;
    }
    simdgroup_matrix<float, 8, 8> ag[TILES], au[TILES];
    for (uint tl = 0; tl < TILES; tl++) {
        ag[tl] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
        au[tl] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
    }
    for (uint kb = 0; kb < K; kb += BLOCK) {
        uint xk = kb + (fm / 2) * P + (fm % 2) * (P / 2);
        uint4 pg = *(const device uint4 *)((const device uchar *)gw + ch * BYTES + (fn / 2) * 16 + kb / 2);
        uint4 pu = *(const device uint4 *)((const device uchar *)uw + ch * BYTES + (fn / 2) * 16 + kb / 2);
        uint g = (ch * K + kb + (fn / 2) * P) / 64;
        float sg = float(gs[g]), bg = float(gb[g]), su = float(us[g]), bu = float(ub[g]);
#pragma unroll
        for (uint c = 0; c < 4; c++) {
            float4 xv[TILES * 2];
            for (uint r = 0; r < TILES * 2; r++)
                xv[r] = *(const device float4 *)(xs[r] + xk + c * 4);
#pragma unroll
            for (uint j = 0; j < 4; j++) {
                uint t = c * 4 + j;
                uint lo = (pg[t / 8] >> (4 * (t % 8))) & 0xf, hi = (pg[2 + t / 8] >> (4 * (t % 8))) & 0xf;
                simdgroup_matrix<IN_T, 8, 8> A, U;
                A.thread_elements()[0] = IN_T(fma(sg, float(lo), bg));
                A.thread_elements()[1] = IN_T(fma(sg, float(hi), bg));
                lo = (pu[t / 8] >> (4 * (t % 8))) & 0xf;
                hi = (pu[2 + t / 8] >> (4 * (t % 8))) & 0xf;
                U.thread_elements()[0] = IN_T(fma(su, float(lo), bu));
                U.thread_elements()[1] = IN_T(fma(su, float(hi), bu));
                for (uint tl = 0; tl < TILES; tl++) {
                    simdgroup_matrix<IN_T, 8, 8> B;
                    B.thread_elements()[0] = IN_T(xv[tl * 2][j]);
                    B.thread_elements()[1] = IN_T(xv[tl * 2 + 1][j]);
                    simdgroup_multiply_accumulate(ag[tl], A, B, ag[tl]);
                    simdgroup_multiply_accumulate(au[tl], U, B, au[tl]);
                }
            }
        }
    }
    for (uint tl = 0; tl < TILES; tl++) {
        float2 g2 = float2(ag[tl].thread_elements()[0], ag[tl].thread_elements()[1]);
        float2 u2 = float2(au[tl].thread_elements()[0], au[tl].thread_elements()[1]);
        float2 y = g2 / (1.0f + exp(-g2)) * u2;
        if (live[tl * 2])
            out[dst[tl * 2] * N + ch] = y.x;
        if (live[tl * 2 + 1])
            out[dst[tl * 2 + 1] * N + ch] = y.y;
    }
}
