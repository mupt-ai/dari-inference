// Gated DeltaNet few-row layer (3..16 rows, KD == VD == 128) in one launch, using
// simdgroup_float8x8 matrix tiles for S @ [q, k] instead of scalar loops over KD.
// Bit-exact float32 arithmetic; each of the 4 simdgroups owns 32 columns of VD (4 tiles of 8).
constexpr uint C = 2 * KH * KD + VH * VD, SHARE = VH / KH, SIMDS = (VD + 31) / 32;
constexpr uint PAIRS = R * (R + 1) / 2;
constexpr uint RT = (R + 7) / 8;
constexpr uint RP = RT * 8;
static_assert(KD == 128 && VD == 128 && SIMDS == 4, "128-dim DeltaNet");
uint c = thread_index_in_threadgroup, vh = threadgroup_position_in_grid.x, kh = vh / SHARE;
uint simd = simdgroup_index_in_threadgroup;
bool first = thread_index_in_simdgroup == 0;
uint width = read_shape[1], keep = kept_shape[0];

threadgroup float lengths[SIMDS][2 * R];
threadgroup float tq[RP * KD], tk[RP * KD];
threadgroup float dots[SIMDS][2 * PAIRS];
threadgroup float tg[R], tcum[R], tbeta[R];
threadgroup float tkk[PAIRS], tkq[PAIRS];
float v[R];

// Scope q[R], k[R] so their registers are released before the 8x8 MMA accumulators.
{
    float q[R], k[R];
    uint cq = kh * KD + c, ck = (KH + kh) * KD + c, cv = 2 * KH * KD + vh * VD + c;
    for (uint i = 0; i < R; i++) {
        float aq = 0, ak = 0, av = 0;
#pragma unroll
        for (uint j = 0; j < TAPS; j++) {
            uint row = back[j * R + i];
            bool old = row < keep;
            uint at = old ? row * C : (row - keep) * width;
            aq += (old ? kept[at + cq] : read[at + cq]) * conv[cq * TAPS + j];
            ak += (old ? kept[at + ck] : read[at + ck]) * conv[ck * TAPS + j];
            av += (old ? kept[at + cv] : read[at + cv]) * conv[cv * TAPS + j];
        }
        q[i] = aq / (1.0f + exp(-aq));
        k[i] = ak / (1.0f + exp(-ak));
        v[i] = av / (1.0f + exp(-av));
    }
    for (uint i = 0; i < R; i++) {
        float a = simd_sum(q[i] * q[i]), b = simd_sum(k[i] * k[i]);
        if (first) {
            lengths[simd][2 * i] = a;
            lengths[simd][2 * i + 1] = b;
        }
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (uint i = 0; i < R; i++) {
        float a = 0, b = 0;
        for (uint s = 0; s < SIMDS; s++) {
            a += lengths[s][2 * i];
            b += lengths[s][2 * i + 1];
        }
        q[i] *= rsqrt(a + 1e-6f) * rsqrt(float(KD));
        k[i] *= rsqrt(b + 1e-6f);
        tq[i * KD + c] = q[i];
        tk[i * KD + c] = k[i];
    }
    for (uint i = R; i < RP; i++) {
        tq[i * KD + c] = 0.0f;
        tk[i * KD + c] = 0.0f;
    }
    uint idx = 0;
    for (uint i = 0; i < R; i++)
        for (uint j = 0; j <= i; j++, idx++) {
            float a = simd_sum(k[i] * k[j]), b = simd_sum(q[i] * k[j]);
            if (first) {
                dots[simd][2 * idx] = a;
                dots[simd][2 * idx + 1] = b;
            }
        }
}
for (uint r = c; r < R; r += VD) {
    float b_in = read[r * width + C + VH * VD + vh];
    tbeta[r] = 1.0f / (1.0f + exp(-b_in));
    float a = read[r * width + C + VH * VD + VH + vh] + dt[vh];
    tg[r] = rate[vh] * (max(a, 0.0f) + log(1.0f + exp(-abs(a))));
}
threadgroup_barrier(mem_flags::mem_threadgroup);
for (uint p = c; p < PAIRS; p += VD) {
    float a = 0, b = 0;
    for (uint s = 0; s < SIMDS; s++) {
        a += dots[s][2 * p];
        b += dots[s][2 * p + 1];
    }
    tkk[p] = a;
    tkq[p] = b;
}
for (uint r = c; r < R; r += VD) {
    float sum = 0;
    for (uint j = 0; j < R; j++)
        sum += within[r * R + j] * tg[j];
    tcum[r] = sum;
}
for (uint i = 0; i < R; i++)
    keys[(i * VH + vh) * KD + c] = tk[i * KD + c];
threadgroup_barrier(mem_flags::mem_threadgroup);
if (c == 0) {
    for (uint i = 0; i < R; i++)
        decays[i * VH + vh] = tcum[i];
}

// Compute sq = tq @ S[vh] and sk = tk @ S[vh] via 8x8 simdgroup matrix tiles.
{
    const device float *S_head = S + vh * KD * VD;
    uint col0 = simd * 32;
    simdgroup_float8x8 acc_q[RT][4], acc_k[RT][4];
    for (uint rt = 0; rt < RT; rt++)
        for (uint t = 0; t < 4; t++) {
            acc_q[rt][t] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
            acc_k[rt][t] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);
        }
    for (uint kd = 0; kd < KD; kd += 8) {
        simdgroup_float8x8 B[4];
#pragma unroll
        for (uint t = 0; t < 4; t++)
            simdgroup_load(B[t], S_head + kd * VD + col0 + t * 8, VD);
        for (uint rt = 0; rt < RT; rt++) {
            simdgroup_float8x8 Aq, Ak;
            simdgroup_load(Aq, tq + (rt * 8) * KD + kd, KD);
            simdgroup_load(Ak, tk + (rt * 8) * KD + kd, KD);
#pragma unroll
            for (uint t = 0; t < 4; t++) {
                simdgroup_multiply_accumulate(acc_q[rt][t], Aq, B[t], acc_q[rt][t]);
                simdgroup_multiply_accumulate(acc_k[rt][t], Ak, B[t], acc_k[rt][t]);
            }
        }
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    // Reuse tq/tk buffers for sq/sk.
    for (uint rt = 0; rt < RT; rt++)
        for (uint t = 0; t < 4; t++) {
            simdgroup_store(acc_q[rt][t], tq + (rt * 8) * VD + col0 + t * 8, VD);
            simdgroup_store(acc_k[rt][t], tk + (rt * 8) * VD + col0 + t * 8, VD);
        }
}
threadgroup_barrier(mem_flags::mem_threadgroup);

float d[R], o[R];
for (uint i = 0; i < R; i++) {
    float ci = tcum[i];
    float from_state = exp(ci);
    float acc = v[i] - from_state * tk[i * VD + c];
    float sum = from_state * tq[i * VD + c];
    uint row_base = i * (i + 1) / 2;
    for (uint j = 0; j < i; j++) {
        if (within[i * R + j] == 0)
            continue;
        float carried = exp(ci - tcum[j]) * d[j];
        acc -= carried * tkk[row_base + j];
        sum += carried * tkq[row_base + j];
    }
    d[i] = tbeta[i] * acc;
    o[i] = sum + tkq[row_base + i] * d[i];
    deltas[(i * VH + vh) * VD + c] = d[i];
}
threadgroup float sizes[SIMDS][R];
for (uint i = 0; i < R; i++) {
    float a = simd_sum(o[i] * o[i]);
    if (first)
        sizes[simd][i] = a;
}
threadgroup_barrier(mem_flags::mem_threadgroup);
for (uint i = 0; i < R; i++) {
    float a = 0;
    for (uint s = 0; s < SIMDS; s++)
        a += sizes[s][i];
    uint at = i * VH * VD + vh * VD + c;
    gated[at] = o[i] * rsqrt(a / VD + 1e-6f) * norm[c] / (1.0f + exp(-read[i * width + C + vh * VD + c]));
}
