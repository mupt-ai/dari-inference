// The DeltaNet state after the row that ends a committed path, from the state before the rows:
// S' = e^cum_last S + sum over the path's rows j of e^(cum_last - cum_j) k_j (x) delta_j.
// A thread is one element of the state. `path[j]` is 1 for the rows of the path and `last[0]`
// its final row; `keys`, `deltas` and `decays` are delta_few.metal's.
uint c = thread_position_in_grid.x, kd = thread_position_in_grid.y, vh = thread_position_in_grid.z;
uint end = last[0];
float to = decays[end * VH + vh];
float s = exp(to) * S[(vh * KD + kd) * VD + c];
for (uint j = 0; j < R; j++)
    if (path[j] != 0)
        s += exp(to - decays[j * VH + vh]) * keys[(j * VH + vh) * KD + kd] * deltas[(j * VH + vh) * VD + c];
state[(vh * KD + kd) * VD + c] = s;
