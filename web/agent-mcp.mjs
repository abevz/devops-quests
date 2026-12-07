function shellArgument(value) {
  return /^[\w./:@-]+$/.test(value) ? value : "'" + value.replaceAll("'", "'\\''") + "'";
}

export function claudeCodeCommand(mcpUrl, token) {
  const header = "Authorization: Bearer " + token;
  const quotedHeader = /^dqa_[\w-]+$/.test(token) ? '"' + header + '"' : shellArgument(header);
  return "claude mcp remove devops-quests 2>/dev/null || true; " +
    "claude mcp add --transport http devops-quests " + shellArgument(mcpUrl) + " --header " + quotedHeader;
}

export function mcpClientJson(mcpUrl, token) {
  return JSON.stringify({ mcpServers: {
    "devops-quests": { url: mcpUrl, headers: { Authorization: "Bearer " + token } },
  } }, null, 2);
}

export function agentButtonVisible(target) {
  return target?.kind === "quest"
    ? target.status === "active" && !target.preparing && target.mode !== "exam"
    : target?.kind === "lab" && target.status === "running";
}
