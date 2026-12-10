// Grouped down projection weighted by routing coefficient, reading each active expert's 4-bit
// down matrix once for all rows that routed to it (including the shared expert E). Experts with
// 1..4 routes use exact FP32 coalesced lane-group matvecs with zero wasted ALU; experts with 5..16
// routes use 8x8 / 8x16 simdgroup tiles.
template <uint NR, uint LANES, uint RPL, uint K, uint N, typename SC_T, typename R_PTR, typename C_PTR>
METAL_FUNC void contract_lanes(
    const device float *y,
    const device uint *dw, const device SC_T *ds, const device SC_T *db,
    R_PTR routed, C_PTR coeff, uint row0, uint q, device float *out) {
    constexpr uint WORDS = K / 8, GROUPS = K / 64, STEP = LANES * 4;
    uint src[NR];
    for (uint r = 0; r < NR; r++)
        src[r] = routed[r] * K;
    float acc[RPL][NR];
    for (uint j = 0; j < RPL; j++)
        for (uint r = 0; r < NR; r++)
            acc[j][r] = 0.0f;
    for (uint w0 = q * 4; w0 < WORDS; w0 += STEP) {
        uint k0 = w0 * 8, grp = k0 / 64;
        uint4 pd[RPL];
        float sd[RPL], bd[RPL];
        for (uint j = 0; j < RPL; j++) {
            uint ch = row0 + j;
            pd[j] = *(const device uint4 *)(dw + ch * WORDS + w0);
            uint gi = ch * GROUPS + grp;
            sd[j] = float(ds[gi]); bd[j] = float(db[gi]);
        }
        float ad[RPL][NR];
        for (uint j = 0; j < RPL; j++)
            for (uint r = 0; r < NR; r++)
                ad[j][r] = 0.0f;
        float ys[NR];
        for (uint r = 0; r < NR; r++)
            ys[r] = 0.0f;
#pragma unroll
        for (uint c = 0; c < 4; c++) {
            float4 yv0[NR], yv1[NR];
            for (uint r = 0; r < NR; r++) {
                const device float4 *yp = (const device float4 *)(y + src[r] + k0 + c * 8);
                yv0[r] = yp[0];
                yv1[r] = yp[1];
                float4 s = yv0[r] + yv1[r];
                ys[r] += s.x + s.y + s.z + s.w;
            }
            for (uint j = 0; j < RPL; j++) {
                uint wd = pd[j][c];
                float4 d0 = float4(wd & 15u, (wd >> 4) & 15u, (wd >> 8) & 15u, (wd >> 12) & 15u);
                float4 d1 = float4((wd >> 16) & 15u, (wd >> 20) & 15u, (wd >> 24) & 15u, wd >> 28);
                for (uint r = 0; r < NR; r++)
                    ad[j][r] += dot(d0, yv0[r]) + dot(d1, yv1[r]);
            }
        }
        for (uint j = 0; j < RPL; j++)
            for (uint r = 0; r < NR; r++)
                acc[j][r] += sd[j] * ad[j][r] + bd[j] * ys[r];
    }
    for (uint r = 0; r < NR; r++) {
        uint dest = routed[r];
        float w = coeff[dest];
        for (uint j = 0; j < RPL; j++) {
            float d = acc[j][r];
            for (uint o = LANES / 2; o > 0; o /= 2)
                d += simd_shuffle_xor(d, o);
            if (q == 0)
                out[dest * N + row0 + j] = w * d;
        }
    }
}

template <typename IN_T, uint TILES, uint K, uint N, typename SC_T, typename R_PTR, typename C_PTR>
METAL_FUNC void contract_mma(
    const device float *y,
    const device uint *dw, const device SC_T *ds, const device SC_T *db,
    R_PTR routed, C_PTR coeff, uint routes, uint n0, uint lane, device float *out) {
    constexpr uint P = 32, BLOCK = 128, BYTES = K / 2;
    uint qid = lane / 4, fm = (qid & 4) + (lane / 2) % 4, fn = (qid & 2) * 2 + (lane % 2) * 2;
    uint ch = n0 + fm;
    const device float *ys[TILES * 2];
    bool live[TILES * 2];
    uint dst[TILES * 2];
    for (uint tl = 0; tl < TILES; tl++) {
        uint i0 = tl * 8 + fn, i1 = i0 + 1;
        live[tl * 2] = i0 < routes;
        live[tl * 2 + 1] = i1 < routes;
        dst[tl * 2] = routed[min(i0, routes - 1)];
        dst[tl * 2 + 1] = routed[min(i1, routes - 1)];
        ys[tl * 2] = y + dst[tl * 2] * K;
        ys[tl * 2 + 1] = y + dst[tl * 2 + 1] * K;
    }
    simdgroup_matrix<float, 8, 8> acc[TILES];
    for (uint tl = 0; tl < TILES; tl++)
        acc[tl] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
    for (uint kb = 0; kb < K; kb += BLOCK) {
        uint xk = kb + (fm / 2) * P + (fm % 2) * (P / 2);
        uint4 pd = *(const device uint4 *)((const device uchar *)dw + ch * BYTES + (fn / 2) * 16 + kb / 2);
        uint g = (ch * K + kb + (fn / 2) * P) / 64;
        float s = float(ds[g]), b = float(db[g]);
#pragma unroll
        for (uint c = 0; c < 4; c++) {
            float4 yv[TILES * 2];
            for (uint r = 0; r < TILES * 2; r++)
                yv[r] = *(const device float4 *)(ys[r] + xk + c * 4);
#pragma unroll
            for (uint j = 0; j < 4; j++) {
                uint t = c * 4 + j;
                uint lo = (pd[t / 8] >> (4 * (t % 8))) & 0xf, hi = (pd[2 + t / 8] >> (4 * (t % 8))) & 0xf;
                simdgroup_matrix<IN_T, 8, 8> A;
                A.thread_elements()[0] = IN_T(fma(s, float(lo), b));
                A.thread_elements()[1] = IN_T(fma(s, float(hi), b));
                for (uint tl = 0; tl < TILES; tl++) {
                    simdgroup_matrix<IN_T, 8, 8> B;
                    B.thread_elements()[0] = IN_T(yv[tl * 2][j]);
                    B.thread_elements()[1] = IN_T(yv[tl * 2 + 1][j]);
                    simdgroup_multiply_accumulate(acc[tl], A, B, acc[tl]);
                }
            }
        }
    }
    for (uint tl = 0; tl < TILES; tl++) {
        float2 c2 = float2(acc[tl].thread_elements()[0], acc[tl].thread_elements()[1]);
        if (live[tl * 2])
            out[dst[tl * 2] * N + ch] = coeff[dst[tl * 2]] * c2.x;
        if (live[tl * 2 + 1])
            out[dst[tl * 2 + 1] * N + ch] = coeff[dst[tl * 2 + 1]] * c2.y;
    }
}
