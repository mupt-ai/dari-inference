// Expand a chain's block bitmask `chosen_bits` [R, words] and each row's open block into the
// boolean mask [R, total] that scaled_dot_product_attention reads. One thread per (token, row).
uint k = thread_position_in_grid.x;
uint r = thread_position_in_grid.y;
uint total = dims[0], T = dims[1], group = dims[2], words = dims[3];
if (k >= total)
    return;
uint pos = T + r;
uint open_start = ((pos + 1) / group) * group;
bool allowed;
if (k < open_start) {
    uint b = k / group;
    allowed = ((chosen_bits[r * words + (b >> 5)] >> (b & 31u)) & 1u) != 0u;
} else {
    allowed = (k <= pos);
}
mask[r * total + k] = allowed;
