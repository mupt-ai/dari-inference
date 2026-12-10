// Fused PLE depthwise causal conv + SiLU + residual add + optional next-mix RMSNorm
// for 1..16 decode rows: reads kept conv state and fresh normed PLE values directly
// (no concatenation), computes h_out = h + (value + silu(conv)), and when DO_NORM is set
// also writes normalized streams `n_out` for the following tiled mix in one coalesced pass.
constexpr uint NT = H / PER;
constexpr uint VEC = PER / 4;
constexpr uint H4 = H / 4;
constexpr uint W4 = STREAMS * H4;
constexpr uint SIMDS = (NT + 31) / 32;
uint stream = threadgroup_position_in_grid.x;
uint tid = thread_index_in_threadgroup;
uint r = threadgroup_position_in_grid.y;
uint s_off4 = stream * H4;
uint r_off4 = r * W4 + s_off4;

const device float4 *hp = (const device float4 *)h + r_off4;
const device float4 *vp = (const device float4 *)value + r_off4;
const device float4 *kp = (const device float4 *)kept;
const device float4 *np_in = (const device float4 *)normed;
device float4 *op = (device float4 *)out + r_off4;

uint rows_at[TAPS];
#pragma unroll
for (uint j = 0; j < TAPS; j++)
    rows_at[j] = back[j * COUNT + r];

float4 v[VEC];
float squares = 0;
#pragma unroll
for (uint k = 0; k < VEC; k++) {
    uint idx = tid + k * NT;
    uint ch4 = s_off4 + idx;
    uint ch0 = ch4 * 4;
    float4 acc = float4(0.0f);
    if constexpr (TAPS == 4) {
        const device float4 *cw = (const device float4 *)conv + ch0;
        float4 c0 = cw[0], c1 = cw[1], c2 = cw[2], c3 = cw[3];
        float4 w0 = float4(c0.x, c1.x, c2.x, c3.x);
        float4 w1 = float4(c0.y, c1.y, c2.y, c3.y);
        float4 w2 = float4(c0.z, c1.z, c2.z, c3.z);
        float4 w3 = float4(c0.w, c1.w, c2.w, c3.w);
        float4 t0 = (rows_at[0] < KEEP) ? kp[rows_at[0] * W4 + ch4] : np_in[(rows_at[0] - KEEP) * W4 + ch4];
        float4 t1 = (rows_at[1] < KEEP) ? kp[rows_at[1] * W4 + ch4] : np_in[(rows_at[1] - KEEP) * W4 + ch4];
        float4 t2 = (rows_at[2] < KEEP) ? kp[rows_at[2] * W4 + ch4] : np_in[(rows_at[2] - KEEP) * W4 + ch4];
        float4 t3 = (rows_at[3] < KEEP) ? kp[rows_at[3] * W4 + ch4] : np_in[(rows_at[3] - KEEP) * W4 + ch4];
        acc = t0 * w0 + t1 * w1 + t2 * w2 + t3 * w3;
    } else {
#pragma unroll
        for (uint j = 0; j < TAPS; j++) {
            uint row = rows_at[j];
            float4 tap = (row < KEEP) ? kp[row * W4 + ch4] : np_in[(row - KEEP) * W4 + ch4];
            float4 w = float4(
                conv[(ch0 + 0) * TAPS + j],
                conv[(ch0 + 1) * TAPS + j],
                conv[(ch0 + 2) * TAPS + j],
                conv[(ch0 + 3) * TAPS + j]
            );
            acc += tap * w;
        }
    }
    float4 conv_out = acc / (1.0f + exp(-acc));
    v[k] = hp[idx] + (vp[idx] + conv_out);
    op[idx] = v[k];
    if constexpr (DO_NORM != 0)
        squares += dot(v[k], v[k]);
}
if constexpr (DO_NORM != 0) {
    threadgroup float partial[SIMDS];
    squares = simd_sum(squares);
    if (thread_index_in_simdgroup == 0)
        partial[simdgroup_index_in_threadgroup] = squares;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    squares = 0;
    for (uint s = 0; s < SIMDS; s++)
        squares += partial[s];
    float scale = rsqrt(squares / float(H) + 1e-6f);
    uint norm_off4 = (NORM == H) ? 0 : s_off4;
    const device float4 *nw = (const device float4 *)norm + norm_off4;
    device float4 *out_n = (device float4 *)n_out + r_off4;
#pragma unroll
    for (uint k = 0; k < VEC; k++) {
        uint idx = tid + k * NT;
        out_n[idx] = v[k] * scale * (1.0f + nw[idx]);
    }
}
