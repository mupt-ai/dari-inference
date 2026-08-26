import { expect, test } from "bun:test";

import { buildStackedSkillTrendRows } from "../src/routes/observability/toolSkillTrendData";

test("aggregates use and file-read evidence across selected skills", () => {
  const startMs = Date.parse("2026-08-25T00:00:00Z");
  const result = buildStackedSkillTrendRows(
    [
      {
        bucket_start: "2026-08-25T00:00:10Z",
        capability_id: "skill-a",
        observed_name: "Skill A",
        uses: 2,
        file_reads: 1,
      },
      {
        bucket_start: "2026-08-25T00:00:30Z",
        capability_id: "skill-b",
        observed_name: "Skill B",
        uses: 3,
        file_reads: 4,
      },
      {
        bucket_start: "2026-08-25T00:00:45Z",
        capability_id: "skill-c",
        observed_name: "Skill C",
        uses: 100,
        file_reads: 100,
      },
      {
        bucket_start: "2026-08-24T23:59:00Z",
        capability_id: "skill-a",
        observed_name: "Skill A",
        uses: 100,
        file_reads: 100,
      },
    ],
    ["skill-a", "skill-b"],
    { startMs, endMs: startMs + 2 * 60_000 },
  );

  expect(result.rows[0]?.skill_uses).toBe(5);
  expect(result.rows[0]?.skill_file_reads).toBe(5);
  expect(result.totalOccurrences).toBe(10);
});
