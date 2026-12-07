// The weights each row of a chain gives the deltas of the rows before it, for every value head:
// `below` [VH, R, R] is what row i's delta takes from row j's (j < i), beta_i e^(cum_i - cum_j)
// k_i . k_j, and `onto` [VH, R, R] what row i's output takes from it (j <= i), e^(cum_i - cum_j)
// q_i . k_j. Zero above. `gram` [KH, 2 R, R] holds the keys' products with the keys, then the
// queries'. A thread owns one pair of rows of one head.
constexpr uint SHARE = VH / KH;
uint R = rows[0];  // not a constant: a chunk may have any number of rows
uint j = thread_position_in_grid.x, i = thread_position_in_grid.y;
uint vh = thread_position_in_grid.z, kh = vh / SHARE, at = (vh * R + i) * R + j;
float carried = j <= i ? exp(cum[i * VH + vh] - cum[j * VH + vh]) : 0;
below[at] = j < i ? beta[i * VH + vh] * carried * gram[(kh * 2 * R + i) * R + j] : 0;
onto[at] = carried * gram[(kh * 2 * R + R + i) * R + j];
