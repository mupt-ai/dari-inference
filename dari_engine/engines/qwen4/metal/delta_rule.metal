// The gated delta rule for R rows that form a chain or a tree, reading the state S once.
// Along a path, S_i = decay_i S_parent + k_i (x) delta_i with delta_i = beta_i (v_i - decay_i
// S_parent' k_i), and the output is S_i' q_i. Written from the committed state S_0 with `cum`
// the summed log decay from S_0 to row i and j running over row i and its ancestors:
//   delta_i = beta_i (v_i - e^cum_i S_0' k_i - sum_{j != i} e^(cum_i - cum_j) (k_j . k_i) delta_j)
//   out_i   = e^cum_i S_0' q_i + sum_j e^(cum_i - cum_j) (k_j . q_i) delta_j
// A thread owns one column c of one value head: it reads that column of S, then walks the rows
// in order (a row's ancestors come before it). `kk` and `kq` are the dot products per key head,
// `within[i, j]` is 1 where j is i or an ancestor of i. Then the state after each of the last
// ENDS rows, which committing a path that ends there takes as it is:
//   S_i = e^cum_i S_0 + sum_j e^(cum_i - cum_j) k_j (x) delta_j
constexpr uint C = 2 * KH * KD + VH * VD, SHARE = VH / KH;
uint c = thread_position_in_grid.x, vh = thread_position_in_grid.y, kh = vh / SHARE;
float sk[R], sq[R], d[R];
for (uint i = 0; i < R; i++)
    sk[i] = sq[i] = 0;
for (uint kd = 0; kd < KD; kd++) {
    float s = S[(vh * KD + kd) * VD + c];
    for (uint i = 0; i < R; i++) {
        sq[i] += s * qkv[i * C + kh * KD + kd];
        sk[i] += s * qkv[i * C + (KH + kh) * KD + kd];
    }
}
for (uint i = 0; i < R; i++) {
    float mine = cum[i * VH + vh], from_state = exp(mine);
    float acc = qkv[i * C + 2 * KH * KD + vh * VD + c] - from_state * sk[i];
    float o = from_state * sq[i];
    for (uint j = 0; j < i; j++) {
        if (within[i * R + j] == 0)
            continue;
        float carried = exp(mine - cum[j * VH + vh]) * d[j];
        acc -= carried * kk[(kh * R + j) * R + i];
        o += carried * kq[(kh * R + i) * R + j];
    }
    d[i] = beta[i * VH + vh] * acc;
    delta[(vh * R + i) * VD + c] = d[i];
    out[(i * VH + vh) * VD + c] = o + kq[(kh * R + i) * R + i] * d[i];
}
for (uint n = 0; n < ENDS; n++) {
    uint i = R - ENDS + n;
    float mine = cum[i * VH + vh], from_state = exp(mine);
    thread float *w = sk;  // free once the rows are walked
    // delta_j read back from memory: past 32 rows, reading d[j] here gave wrong values on an M4.
    for (uint j = 0; j < R; j++)
        w[j] = within[i * R + j] == 0 ? 0 : exp(mine - cum[j * VH + vh]) * delta[(vh * R + j) * VD + c];
    for (uint kd = 0; kd < KD; kd++) {
        float s = from_state * S[(vh * KD + kd) * VD + c];
        for (uint j = 0; j < R; j++)
            s += w[j] * qkv[j * C + (KH + kh) * KD + kd];
        states[((n * VH + vh) * KD + kd) * VD + c] = s;
    }
}
