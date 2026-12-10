// A whole Gated DeltaNet layer between its two matrix reads, for up to 16 rows (a chain or a
// tree), in one launch: what delta_prepare, the two Gram products, delta_rule and delta_out do in
// six. A threadgroup is one value head and a thread one of its VD columns (KD == VD). Pairwise
// dot products (kk, kq) and decays stay in threadgroup memory shared across all VD threads rather
// than per-thread private arrays, avoiding register spills and scaling cleanly to 16 rows. No
// per-row state is written: the committed path's state is folded later by delta_fold.metal.
constexpr uint C = 2 * KH * KD + VH * VD, SHARE = VH / KH, SIMDS = (VD + 31) / 32;
constexpr uint PAIRS = R * (R + 1) / 2;
static_assert(KD == VD, "a thread is a column of the value head and a dimension of the key head");
uint c = thread_index_in_threadgroup, vh = threadgroup_position_in_grid.x, kh = vh / SHARE;
uint simd = simdgroup_index_in_threadgroup;
bool first = thread_index_in_simdgroup == 0;
uint width = read_shape[1], keep = kept_shape[0];

// Queries, keys and values: the causal filter over each row's own ancestors, then SiLU.
float q[R], k[R], v[R];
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
// Unit length for the queries and keys (and the query's 1 / sqrt(KD)), shared with the head.
threadgroup float lengths[SIMDS][2 * R];
threadgroup float tq[R * KD], tk[R * KD];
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
// Lower-triangular dot products (j <= i) reduced once across the threadgroup into TG memory.
threadgroup float dots[SIMDS][2 * PAIRS];
uint idx = 0;
for (uint i = 0; i < R; i++)
    for (uint j = 0; j <= i; j++, idx++) {
        float a = simd_sum(k[i] * k[j]), b = simd_sum(q[i] * k[j]);
        if (first) {
            dots[simd][2 * idx] = a;
            dots[simd][2 * idx + 1] = b;
        }
    }
// Per-row log decay g[r] and beta[r] computed once per row (not R^2 times).
threadgroup float tg[R], tcum[R], tbeta[R];
for (uint r = c; r < R; r += VD) {
    float b_in = read[r * width + C + VH * VD + vh];
    tbeta[r] = 1.0f / (1.0f + exp(-b_in));
    float a = read[r * width + C + VH * VD + VH + vh] + dt[vh];
    tg[r] = rate[vh] * (max(a, 0.0f) + log(1.0f + exp(-abs(a))));
}
threadgroup_barrier(mem_flags::mem_threadgroup);
threadgroup float tkk[PAIRS], tkq[PAIRS];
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
threadgroup_barrier(mem_flags::mem_threadgroup);

// This column of the state against every key and query.
float sk[R], sq[R], d[R], o[R];
for (uint i = 0; i < R; i++)
    sk[i] = sq[i] = 0.0f;
const device float *S_col = S + vh * KD * VD + c;
for (uint kd = 0; kd < KD; kd++) {
    float s = S_col[kd * VD];
    for (uint i = 0; i < R; i++) {
        sq[i] += s * tq[i * KD + kd];
        sk[i] += s * tk[i * KD + kd];
    }
}
for (uint i = 0; i < R; i++) {
    float ci = tcum[i];
    float from_state = exp(ci);
    float acc = v[i] - from_state * sk[i];
    float sum = from_state * sq[i];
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
}
// What the state after any row takes (delta_fold.metal): this column of each row's delta, this
// dimension of its unit key, and the head's log decay to it.
for (uint i = 0; i < R; i++) {
    deltas[(i * VH + vh) * VD + c] = d[i];
    keys[(i * VH + vh) * KD + c] = tk[i * KD + c];
    if (c == 0)
        decays[i * VH + vh] = tcum[i];
}
// The output: each head at unit RMS, scaled by `norm` and gated by sigmoid(z).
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
