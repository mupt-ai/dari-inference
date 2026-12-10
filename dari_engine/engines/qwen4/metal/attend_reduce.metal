// Combine split-K FlashDecoding partials (m, l, o) per (row, head), normalize, and apply
// sigmoid(gate) in place before the output projection.
uint d4 = thread_position_in_grid.x;
uint head = thread_position_in_grid.y;
uint r = thread_position_in_grid.z;
uint base = (r * NH + head) * SPLITS;
float m = -INFINITY;
for (uint s = 0; s < SPLITS; s++)
    m = max(m, pm[base + s]);
float l = 0.0f;
float4 acc = 0.0f;
for (uint s = 0; s < SPLITS; s++) {
    float ls = pl[base + s];
    if (ls == 0.0f)
        continue;
    float w = exp(pm[base + s] - m);
    l += ls * w;
    acc += w * *(const device float4 *)(po + (base + s) * HD + d4 * 4);
}
uint out_at = (r * NH + head) * HD + d4 * 4;
float4 g = *(const device float4 *)(gate + out_at);
float inv_l = l > 0.0f ? 1.0f / l : 0.0f;
*(device float4 *)(out + out_at) = (acc * inv_l) / (1.0f + exp(-g));
