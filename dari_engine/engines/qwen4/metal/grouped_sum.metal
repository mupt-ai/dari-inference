// Sum each row's weighted expert outputs across its SLOTS routes (routed + shared).
uint c = thread_position_in_grid.x * 4, r = thread_position_in_grid.y;
float4 acc = 0;
for (uint s = 0; s < SLOTS; s++)
    acc += *(const device float4 *)(tmp + (r * SLOTS + s) * H + c);
*(device float4 *)(out + r * H + c) = acc;
