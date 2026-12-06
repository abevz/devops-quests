import test from "node:test";
import assert from "node:assert/strict";
import { formatDuration, metricRows } from "../web/metrics.mjs";

const translate = (key, values) => {
  if (key === "metrics.duration") return values.minutes + "m " + values.seconds + "s";
  if (key === "metrics.condition_count") return values.condition + " (" + values.count + ")";
  return key;
};

test("formats zero, minutes and missing times", () => {
  assert.equal(formatDuration(null, translate), "—");
  assert.equal(formatDuration(0, translate), "0m 0s");
  assert.equal(formatDuration(125, translate), "2m 5s");
});

test("keeps the backend ranking and returns plain display labels", () => {
  const unknown = {
    level: 2, hint_steps: { 1: 0, 2: 0, 3: 0 }, check_failures: 0,
    check_runs: 0, top_conditions: [], median_seconds: null,
  };
  const problem = {
    ...unknown, level: 38, hint_steps: { 1: 3, 2: 2, 3: 1 }, check_failures: 7,
    check_runs: 9, top_conditions: [{ condition: "role_defaults", count: 6 }],
    median_seconds: 70,
  };
  assert.deepEqual(metricRows([problem, unknown],
    [{ id: 38, skill: { en: "<Role defaults>" }, track: "Ansible" }],
    (title) => title.en, translate), [
    { label: "#038 <Role defaults>", track: "track.Ansible", hints: "3 / 2 / 1",
      checks: "7 / 9", condition: "role_defaults (6)", time: "1m 10s" },
    { label: "#002", track: "", hints: "0 / 0 / 0", checks: "0 / 0", condition: "—", time: "—" },
  ]);
});
