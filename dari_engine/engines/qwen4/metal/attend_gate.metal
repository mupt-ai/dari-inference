// Fused attention output transpose ([1, NH, R, HD] -> [R, NH * HD]) and sigmoid gate for a
// prompt chunk, written directly in the output projection's precision (OUT). When WIDTH > 0,
// `gate` is the raw input projection `read` [R, WIDTH] and each head's gate lies at
// `(h * 2 + 1) * HD + d`, avoiding copying the strided gate slice.
uint i = thread_position_in_grid.x;
uint r = thread_position_in_grid.y;
uint count = rows[0];
uint h = i / HD, d = i % HD;
float o = float(out[(h * count + r) * HD + d]);
uint g_at = WIDTH ? (r * WIDTH + (h * 2 + 1) * HD + d) : (r * NH * HD + i);
float g = float(gate[g_at]);
gated[r * NH * HD + i] = OUT(o / (1.0f + exp(-g)));
