export function formatDuration(seconds, translate) {
  if (seconds == null) return "—";
  return translate("metrics.duration", {
    minutes: Math.floor(seconds / 60),
    seconds: seconds % 60,
  });
}

export function metricRows(quests, levels, readTitle, translate) {
  const byId = new Map(levels.map((level) => [level.id, level]));
  return quests.map((quest) => {
    const level = byId.get(quest.level);
    const condition = quest.top_conditions[0];
    const title = level ? " " + readTitle(level.skill) : "";
    return {
      label: "#" + String(quest.level).padStart(3, "0") + title,
      track: level ? translate("track." + level.track) : "",
      hints: [1, 2, 3].map((step) => quest.hint_steps[step]).join(" / "),
      checks: quest.check_failures + " / " + quest.check_runs,
      condition: condition ? translate("metrics.condition_count", condition) : "—",
      time: formatDuration(quest.median_seconds, translate),
    };
  });
}
