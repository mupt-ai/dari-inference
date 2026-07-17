import { fetchSwebenchRowsFromHf, fetchTaskRowsByInstanceIdFromHf, type SwebenchTaskRow } from "../../adapters/swebench/swebench_rows.js";
import type { RowSelection } from "./flags.js";

export async function loadRows(selection: RowSelection & { dataset: string; config: string; split: string }): Promise<SwebenchTaskRow[]> {
  const { instanceIds, offset, limit, dataset, config, split } = selection;
  if (instanceIds.length > 0) {
    const selected = instanceIds.slice(offset, offset + limit);
    return await fetchTaskRowsByInstanceIdFromHf({ dataset, config, split, instanceIds: selected });
  }
  return await fetchSwebenchRowsFromHf({ dataset, config, split, offset, limit });
}
