// Single-launch counting-sort and tile planner for experts.tiled (E <= 256): counts routes
// per expert, computes 8-route tile starts via parallel prefix sum, fills `owner` [cap_tiles],
// and scatters `source` [capacity] and `where` [count] in one 256-thread threadgroup.
constexpr uint SIZE = 8;
uint tid = thread_position_in_threadgroup.x;
uint count = dims[0];
uint capacity = dims[1];
uint cap_tiles = capacity / SIZE;

threadgroup atomic_uint cnt[E];
threadgroup uint sg_tot[8];
threadgroup uint t_start[E];
threadgroup uint total_tiles;

if (tid < E)
    atomic_store_explicit(&cnt[tid], 0u, memory_order_relaxed);
for (uint p = tid; p < capacity; p += 256)
    source[p] = 0u;
threadgroup_barrier(mem_flags::mem_threadgroup);

for (uint i = tid; i < count; i += 256)
    atomic_fetch_add_explicit(&cnt[index[i]], 1u, memory_order_relaxed);
threadgroup_barrier(mem_flags::mem_threadgroup);

uint c = (tid < E) ? atomic_load_explicit(&cnt[tid], memory_order_relaxed) : 0u;
uint t = (c + SIZE - 1u) / SIZE;
uint t_local = simd_prefix_exclusive_sum(t);
if (thread_index_in_simdgroup == 31)
    sg_tot[tid >> 5] = t_local + t;
threadgroup_barrier(mem_flags::mem_threadgroup);

if (tid < 32) {
    uint s = (tid < 8) ? sg_tot[tid] : 0u;
    uint ps = simd_prefix_exclusive_sum(s);
    if (tid < 8)
        sg_tot[tid] = ps;
}
threadgroup_barrier(mem_flags::mem_threadgroup);

uint start = t_local + sg_tot[tid >> 5];
if (tid < E) {
    t_start[tid] = start;
    for (uint k = 0; k < t; k++)
        owner[start + k] = tid;
    atomic_store_explicit(&cnt[tid], 0u, memory_order_relaxed);
}
if (tid == E - 1)
    total_tiles = start + t;
threadgroup_barrier(mem_flags::mem_threadgroup);

for (uint k = total_tiles + tid; k < cap_tiles; k += 256)
    owner[k] = E;

for (uint i = tid; i < count; i += 256) {
    uint e = index[i];
    uint off = atomic_fetch_add_explicit(&cnt[e], 1u, memory_order_relaxed);
    uint pos = t_start[e] * SIZE + off;
    source[pos] = i / SLOTS;
    where[i] = pos;
}
