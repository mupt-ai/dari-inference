// Single-launch counting-sort planner for experts.grouped (E <= 256): sorts routes by expert
// into `sorted_experts`, computes each sorted route's source row `src_rows`, and writes the
// inverse permutation `inv` in one 256-thread threadgroup (replacing argsort + gather + invert).
uint tid = thread_position_in_threadgroup.x;
uint count = dims[0];
uint rows = dims[1];

threadgroup atomic_uint cnt[E];
threadgroup uint sg_tot[8];
threadgroup uint e_start[E];

if (tid < E)
    atomic_store_explicit(&cnt[tid], 0u, memory_order_relaxed);
threadgroup_barrier(mem_flags::mem_threadgroup);

for (uint i = tid; i < count; i += 256)
    atomic_fetch_add_explicit(&cnt[index[i]], 1u, memory_order_relaxed);
threadgroup_barrier(mem_flags::mem_threadgroup);

uint c = (tid < E) ? atomic_load_explicit(&cnt[tid], memory_order_relaxed) : 0u;
uint c_local = simd_prefix_exclusive_sum(c);
if (thread_index_in_simdgroup == 31)
    sg_tot[tid >> 5] = c_local + c;
threadgroup_barrier(mem_flags::mem_threadgroup);

if (tid < 32) {
    uint s = (tid < 8) ? sg_tot[tid] : 0u;
    uint ps = simd_prefix_exclusive_sum(s);
    if (tid < 8)
        sg_tot[tid] = ps;
}
threadgroup_barrier(mem_flags::mem_threadgroup);

if (tid < E) {
    e_start[tid] = c_local + sg_tot[tid >> 5];
    atomic_store_explicit(&cnt[tid], 0u, memory_order_relaxed);
}
threadgroup_barrier(mem_flags::mem_threadgroup);

for (uint i = tid; i < count; i += 256) {
    uint e = index[i];
    uint pos = e_start[e] + atomic_fetch_add_explicit(&cnt[e], 1u, memory_order_relaxed);
    sorted_experts[pos] = e;
    uint r = i / SLOTS;
    src_rows[pos] = (r < rows) ? r : (rows - 1u);
    inv[i] = pos;
}
