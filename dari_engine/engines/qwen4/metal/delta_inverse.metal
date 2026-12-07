// The chain cut into blocks of B rows: the inverse of I + `below` within each block, `inverse`
// [VH, R, B] (row i holds its block's row). A thread owns one column of one block of one head
// and solves down it.
uint R = rows[0];  // not a constant: a chunk may have any number of rows
uint c = thread_position_in_grid.x, start = thread_position_in_grid.y * B;
uint vh = thread_position_in_grid.z, here = min(uint(B), R - start);
float x[B];
for (uint i = 0; i < here; i++) {
    float acc = i == c ? 1 : 0;
    for (uint j = c; j < i; j++)
        acc -= below[(vh * R + start + i) * R + start + j] * x[j];
    x[i] = i < c ? 0 : acc;
    inverse[(vh * R + start + i) * B + c] = x[i];
}
