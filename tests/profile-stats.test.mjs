import test from "node:test";
import assert from "node:assert/strict";
import { trackBreakdown, difficultyBreakdown, reviewRows } from "../web/profile-stats.mjs";

const levels = [
  { id: 2, track: "Ansible", difficulty: "basics", skill: "Inventory", implemented: true },
  { id: 3, track: "Kubernetes", difficulty: "medium", skill: "Service", implemented: true },
  { id: 4, track: "Ansible", difficulty: "basics", skill: "Future", implemented: false },
  { id: 5, track: "Ansible", difficulty: "basics", skill: "Loop", implemented: true },
];
const progress = [{ level: 2, hints: 0 }, { level: 3, hints: 2 }, { level: 4, hints: 0 }];

test("breakdowns respect implemented levels, empty groups and display order", () => {
  assert.deepEqual(trackBreakdown(levels, progress, ["Kubernetes", "Ansible", "Boss"]), [
    { track: "Kubernetes", passed: 1, total: 1, noHint: 0, percent: 100 },
    { track: "Ansible", passed: 1, total: 2, noHint: 1, percent: 50 },
    { track: "Boss", passed: 0, total: 0, noHint: 0, percent: 0 },
  ]);
  assert.equal(trackBreakdown(levels, progress)[0].track, "Ansible");
  assert.deepEqual(trackBreakdown([], []), []);
  assert.deepEqual(difficultyBreakdown(levels, progress), [
    { difficulty: "basics", passed: 1, total: 2, percent: 50 },
    { difficulty: "medium", passed: 1, total: 1, percent: 100 },
    { difficulty: "complex", passed: 0, total: 0, percent: 0 },
    { difficulty: "expert", passed: 0, total: 0, percent: 0 },
  ]);
});

test("review rows use localized labels and handle absent counts and times", () => {
  const translate = (key, values) => values ? values.minutes + ":" + values.seconds : key;
  const readTitle = (title) => title;
  assert.deepEqual(reviewRows([], levels, readTitle, translate), []);
  assert.deepEqual(reviewRows([
    { level: 2, status: "attempted", attempts: 2, hints: 1, check_runs: 0, check_failures: 0, best_seconds: null },
    { level: 3, status: "passed", attempts: 2, hints: 0, check_runs: 3, check_failures: 2, best_seconds: 82 },
  ], levels, readTitle, translate), [
    { level: 2, label: "#002 Inventory", track: "track.Ansible", statusKey: "profile_stats.attempted",
      attempts: 2, hints: 1, checks: "—", time: "—" },
    { level: 3, label: "#003 Service", track: "track.Kubernetes", statusKey: "profile_stats.passed",
      attempts: 2, hints: 0, checks: "2 / 3", time: "1:22" },
  ]);
});
