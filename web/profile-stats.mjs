import { formatDuration } from "./metrics.mjs";

function breakdown(levels, progress, values, field) {
  const best = new Map(progress.map((entry) => [entry.level, entry]));
  return values.map((value) => {
    const group = levels.filter((level) => level.implemented && level[field] === value);
    const completed = group.filter((level) => best.has(level.id));
    const passed = completed.length;
    const total = group.length;
    return {
      [field]: value, passed, total,
      noHint: completed.filter((level) => best.get(level.id).hints === 0).length,
      percent: total ? Math.round(passed / total * 100) : 0,
    };
  });
}

export function trackBreakdown(levels, progress, tracks = [...new Set(levels.map((level) => level.track))]) {
  return breakdown(levels, progress, tracks, "track");
}

export function difficultyBreakdown(levels, progress) {
  return breakdown(levels, progress, ["basics", "medium", "complex", "expert"], "difficulty")
    .map(({ difficulty, passed, total, percent }) => ({ difficulty, passed, total, percent }));
}

export function reviewRows(review, levels, readTitle, translate) {
  const byId = new Map(levels.map((level) => [level.id, level]));
  return review.map((row) => {
    const level = byId.get(row.level);
    const number = "#" + String(row.level).padStart(3, "0");
    return {
      level: row.level,
      label: level ? number + " " + readTitle(level.skill) : number,
      track: level ? translate("track." + level.track) : "",
      statusKey: "profile_stats." + row.status,
      attempts: row.attempts,
      hints: row.hints,
      checks: row.check_runs ? row.check_failures + " / " + row.check_runs : "—",
      time: formatDuration(row.best_seconds, translate),
    };
  });
}
