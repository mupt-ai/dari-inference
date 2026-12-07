// A whole Gated DeltaNet layer between its two matrix reads, for a few rows (a chain or a tree),
// in one launch: what delta_prepare, the two Gram products, delta_rule and delta_out do in six.
// A threadgroup is one value head and a thread one of its VD columns (also one dimension of the
// head's query and key: KD == VD); what the threads of a head need from each other (the lengths
// of its queries and keys, their dot products, the length of its output) they sum together.
//
// `read` holds per row the filter inputs of every channel (KH query heads, KH key heads, VH
// value heads), then the output gate z, then per value head the logits of beta and of the decay.
// `kept` is the filter's state: the rows before these. `back` [TAPS, R] names, per tap, the row
// each row reads among the kept rows followed by these. `within[i, j]` is 1 where row j is row
// i or above it. The rule is delta_rule.metal's; `states` is the state after each row.
constexpr uint C = 2 * KH * KD + VH * VD, SHARE = VH / KH, SIMDS = (VD + 31) / 32;
static_assert(KD == VD, "a thread is a column of the value head and a dimension of the key head");
uint c = thread_index_in_threadgroup, vh = threadgroup_position_in_grid.x, kh = vh / SHARE;
uint simd = simdgroup_index_in_threadgroup;
bool first = thread_index_in_simdgroup == 0;
uint width = read_shape[1], keep = kept_shape[0];

// Queries, keys and values: the causal filter over each row's own ancestors, then SiLU.
float q[R], k[R], v[R];
for (uint i = 0; i < R; i++) {
    float aq = 0, ak = 0, av = 0;
    uint cq = kh * KD + c, ck = (KH + kh) * KD + c, cv = 2 * KH * KD + vh * VD + c;
#pragma unroll
    for (uint j = 0; j < TAPS; j++) {
        uint row = back[j * R + i];
        bool old = row < keep;
        uint at = old ? row * C : (row - keep) * width;
        aq += (old ? kept[at + cq] : read[at + cq]) * conv[cq * TAPS + j];
        ak += (old ? kept[at + ck] : read[at + ck]) * conv[ck * TAPS + j];
        av += (old ? kept[at + cv] : read[at + cv]) * conv[cv * TAPS + j];
    }
    q[i] = aq / (1 + exp(-aq));
    k[i] = ak / (1 + exp(-ak));
    v[i] = av / (1 + exp(-av));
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
// Their dot products: kk[j][i] = k_j . k_i and kq[i][j] = q_i . k_j.
threadgroup float dots[SIMDS][2 * R * R];
for (uint i = 0; i < R; i++)
    for (uint j = 0; j < R; j++) {
        float a = simd_sum(k[i] * k[j]), b = simd_sum(q[i] * k[j]);
        if (first) {
            dots[simd][2 * (i * R + j)] = a;
            dots[simd][2 * (i * R + j) + 1] = b;
        }
    }
threadgroup_barrier(mem_flags::mem_threadgroup);
float kk[R][R], kq[R][R];
for (uint i = 0; i < R; i++)
    for (uint j = 0; j < R; j++) {
        float a = 0, b = 0;
        for (uint s = 0; s < SIMDS; s++) {
            a += dots[s][2 * (i * R + j)];
            b += dots[s][2 * (i * R + j) + 1];
        }
        kk[i][j] = a;
        kq[i][j] = b;
    }
// Per row: the summed log decay from the state to it, and how much of the error it writes.
float cum[R], beta[R];
for (uint i = 0; i < R; i++) {
    beta[i] = 1 / (1 + exp(-read[i * width + C + VH * VD + vh]));
    cum[i] = 0;
    for (uint j = 0; j < R; j++) {
        float a = read[j * width + C + VH * VD + VH + vh] + dt[vh];
        cum[i] += within[i * R + j] * rate[vh] * (max(a, 0.0f) + log(1 + exp(-abs(a))));
    }
}
// This column of the state against every key and query.
float sk[R], sq[R], d[R], o[R];
for (uint i = 0; i < R; i++)
    sk[i] = sq[i] = 0;
for (uint kd = 0; kd < KD; kd++) {
    float s = S[(vh * KD + kd) * VD + c];
    for (uint i = 0; i < R; i++) {
        sq[i] += s * tq[i * KD + kd];
        sk[i] += s * tk[i * KD + kd];
    }
}
for (uint i = 0; i < R; i++) {
    float from_state = exp(cum[i]);
    float acc = v[i] - from_state * sk[i];
    float sum = from_state * sq[i];
    for (uint j = 0; j < i; j++) {
        if (within[i * R + j] == 0)
            continue;
        float carried = exp(cum[i] - cum[j]) * d[j];
        acc -= carried * kk[j][i];
        sum += carried * kq[i][j];
    }
    d[i] = beta[i] * acc;
    o[i] = sum + kq[i][i] * d[i];
}
// The state after each row: S_i = e^cum_i S + sum_j e^(cum_i - cum_j) k_j (x) delta_j.
for (uint i = 0; i < R; i++) {
    float from_state = exp(cum[i]);
    float w[R];
    for (uint j = 0; j < R; j++)
        w[j] = within[i * R + j] == 0 ? 0 : exp(cum[i] - cum[j]) * d[j];
    for (uint kd = 0; kd < KD; kd++) {
        float s = from_state * S[(vh * KD + kd) * VD + c];
        for (uint j = 0; j <= i; j++)
            s += w[j] * tk[j * KD + kd];
        states[((i * VH + vh) * KD + kd) * VD + c] = s;
    }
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
    gated[at] = o[i] * rsqrt(a / VD + 1e-6f) * norm[c] / (1 + exp(-read[i * width + C + vh * VD + c]));
}
