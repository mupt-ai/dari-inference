// The DeltaNet state after the row that ends a committed path, from the state before the rows:
// S' = e^cum_last S + sum over the path's rows j of e^(cum_last - cum_j) k_j (x) delta_j.
// A threadgroup owns VD columns (VD / 4 threads, one float4 per thread) and BLOCK_KD key rows
// of one value head: each thread computes exp(to) and the decayed float4 deltas once, shares
// keys in threadgroup memory, and updates BLOCK_KD rows of S with coalesced float4 I/O.
constexpr uint VD4 = VD / 4;
uint lane = thread_index_in_threadgroup;
uint kd0 = threadgroup_position_in_grid.y * BLOCK_KD;
uint vh = threadgroup_position_in_grid.z;
uint end = last[0];
float to = decays[end * VH + vh];
float e_to = exp(to);
float4 wd[R];
for (uint j = 0; j < R; j++) {
    if (path[j] != 0) {
        float sc = exp(to - decays[j * VH + vh]);
        wd[j] = sc * ((const device float4 *)(deltas + (j * VH + vh) * VD))[lane];
    } else {
        wd[j] = float4(0.0f);
    }
}
threadgroup float tk[R * BLOCK_KD];
for (uint i = lane; i < R * BLOCK_KD; i += VD4) {
    uint j = i / BLOCK_KD, dk = i % BLOCK_KD;
    tk[i] = path[j] != 0 ? keys[(j * VH + vh) * KD + kd0 + dk] : 0.0f;
}
threadgroup_barrier(mem_flags::mem_threadgroup);
uint base4 = (vh * KD + kd0) * VD4 + lane;
const device float4 *Sp = (const device float4 *)S + base4;
device float4 *Op = (device float4 *)state + base4;
for (uint dk = 0; dk < BLOCK_KD; dk++) {
    float4 s = e_to * Sp[dk * VD4];
    for (uint j = 0; j < R; j++)
        s += tk[j * BLOCK_KD + dk] * wd[j];
    Op[dk * VD4] = s;
}
