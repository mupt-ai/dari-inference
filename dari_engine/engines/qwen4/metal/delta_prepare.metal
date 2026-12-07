// Queries, keys and values of a Gated DeltaNet layer for R rows: the causal depthwise filter
// over each row's own ancestors, SiLU, then unit length for the query and key heads (and the
// query's 1 / sqrt(KD)). `history` holds the kept rows of state followed by these rows; `back`
// [TAPS, R] names, per tap, the history row each row reads. A thread owns one channel of one row
// and a threadgroup one head, whose length its simdgroups sum together. Channels are laid out as
// in the checkpoint: KH query heads, KH key heads, VH value heads.
constexpr uint C = 2 * KH * KD + VH * VD;
static_assert(KD == VD, "a threadgroup is one head of any kind");
uint c = thread_position_in_grid.x, r = thread_position_in_grid.y, head = c / KD;
float acc = 0;
#pragma unroll
for (uint j = 0; j < TAPS; j++)
    acc += history[back[j * R + r] * C + c] * conv[c * TAPS + j];
float x = acc / (1 + exp(-acc));
if (head >= 2 * KH) {  // a value head: the whole threadgroup leaves here
    qkv[r * C + c] = x;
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
qkv[r * C + c] = x * rsqrt(squares + 1e-6f) * (head < KH ? rsqrt(float(KD)) : 1);
