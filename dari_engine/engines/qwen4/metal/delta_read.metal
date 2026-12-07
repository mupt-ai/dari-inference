// Queries, keys and values of a Gated DeltaNet layer for a chain of R rows, as
// delta_prepare.metal makes them, read where the layer's input projection left them (`read`,
// WIDTH wide, in its own precision) and written a head at a time: `qk` [KH, 2 R, KD], the keys
// then the queries, and v [VH, R, VD]. Rows before the chain are the KEEP rows of `kept`.
constexpr uint C = 2 * KH * KD + VH * VD;
uint R = rows[0];  // not a constant: a chunk may have any number of rows
static_assert(KD == VD, "a threadgroup is one head of any kind");
uint c = thread_position_in_grid.x, r = thread_position_in_grid.y, head = c / KD, d = c % KD;
float acc = 0;
#pragma unroll
for (uint j = 0; j < TAPS; j++) {
    int from = int(r + j) - int(TAPS - 1);
    float past = from < 0 ? kept[uint(int(KEEP) + from) * C + c] : float(read[uint(from) * WIDTH + c]);
    acc += past * conv[c * TAPS + j];
}
float x = acc / (1 + exp(-acc));
if (head >= 2 * KH) {  // a value head: the whole threadgroup leaves here
    v[((head - 2 * KH) * R + r) * VD + d] = x;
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
    qk[(head * 2 * R + R + r) * KD + d] = x * rsqrt(float(KD));
else
    qk[((head - KH) * 2 * R + r) * KD + d] = x;
