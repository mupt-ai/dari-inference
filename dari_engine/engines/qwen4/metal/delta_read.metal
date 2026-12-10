// Queries, keys, values, update rates (beta), and linear decays (gamma) of a Gated DeltaNet
// layer for a chain of R rows, read where the layer's input projection left them (`read`,
// WIDTH wide, in its own precision) and written in the layout `gated_delta_update` reads:
// `q` [1, R, KH, KD], `k` [1, R, KH, KD], `v` [1, R, VH, VD], `beta` [1, R, VH], and
// `gamma` [1, R, VH] (OUT is their type). Rows before the chain are the KEEP rows of `kept`.
constexpr uint C = 2 * KH * KD + VH * VD;
uint R = rows[0];  // not a constant: a chunk may have any number of rows
static_assert(KD == VD, "a threadgroup is one head of any kind");
uint c = thread_position_in_grid.x, r = thread_position_in_grid.y, head = c / KD, d = c % KD;
if (head == 0 && d < VH) {
    float b = float(read[r * WIDTH + B_OFF + d]);
    float a = float(read[r * WIDTH + B_OFF + VH + d]);
    float x_dt = a + dt[d];
    float m = max(x_dt, 0.0f);
    float sp = m + log(exp(-m) + exp(x_dt - m));
    beta_out[r * VH + d] = OUT(1.0f / (1.0f + exp(-b)));
    gamma_out[r * VH + d] = OUT(exp(decay[d] * sp));
}
float acc = 0;
#pragma unroll
for (uint j = 0; j < TAPS; j++) {
    int from = int(r + j) - int(TAPS - 1);
    float past = from < 0 ? kept[uint(int(KEEP) + from) * C + c] : float(read[uint(from) * WIDTH + c]);
    acc += past * conv[c * TAPS + j];
}
float x = acc / (1 + exp(-acc));
if (head >= 2 * KH) {  // a value head: the whole threadgroup leaves here
    v[(r * VH + (head - 2 * KH)) * VD + d] = OUT(x);
    return;
}
threadgroup float partial[(KD + 31) / 32];
float squares = simd_sum(x * x);
if (thread_index_in_simdgroup == 0)
    partial[simdgroup_index_in_threadgroup] = squares;
threadgroup_barrier(mem_flags::mem_threadgroup);
squares = 0;
for (uint i = 0; i < (KD + 31) / 32; i++)
    squares += partial[i];
x *= rsqrt(squares + 1e-6f);
if (head < KH)
    q[(r * KH + head) * KD + d] = OUT(x * rsqrt(float(KD)));
else
    k[(r * KH + (head - KH)) * KD + d] = OUT(x);
