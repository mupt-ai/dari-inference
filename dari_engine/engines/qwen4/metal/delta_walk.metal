// The row walk of delta_rule.metal for many rows, with S' k_i and S' q_i given (`sk`, `sq`, as
// matrix products outside): a thread owns one column c of one value head and walks the rows in
// order, each against its ancestors' deltas.
constexpr uint SHARE = VH / KH;
uint c = thread_position_in_grid.x, vh = thread_position_in_grid.y, kh = vh / SHARE;
float d[R];
for (uint i = 0; i < R; i++) {
    float mine = cum[i * VH + vh], from_state = exp(mine);
    float acc = v[i * VH * VD + vh * VD + c] - from_state * sk[(vh * R + i) * VD + c];
    float o = from_state * sq[(vh * R + i) * VD + c];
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
