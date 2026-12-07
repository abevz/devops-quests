import assert from "node:assert/strict";
import { test } from "node:test";

import { agentButtonVisible, claudeCodeCommand, mcpClientJson } from "../web/agent-mcp.mjs";

test("agent snippets include the exact endpoint and bearer header", () => {
  const url = "https://example.test/devops/api/mcp";
  const token = "dqa_fixture";
  assert.equal(claudeCodeCommand(url, token),
    'claude mcp add --transport http devops-quests https://example.test/devops/api/mcp --header "Authorization: Bearer dqa_fixture"');
  assert.match(claudeCodeCommand("https://example.test/a'b", token), /'https:\/\/example\.test\/a'\\''b'/);
  assert.deepEqual(JSON.parse(mcpClientJson(url, token)).mcpServers["devops-quests"], {
    url, headers: { Authorization: "Bearer " + token },
  });
});

test("agent button is restricted to playable practice quests and running labs", () => {
  const target = { kind: "quest", status: "active", mode: "normal" };
  assert.equal(agentButtonVisible(target), true);
  assert.equal(agentButtonVisible({ ...target, mode: "exam" }), false);
  assert.equal(agentButtonVisible({ ...target, preparing: true }), false);
  assert.equal(agentButtonVisible({ ...target, status: "passed" }), false);
  assert.equal(agentButtonVisible({ kind: "lab", status: "running" }), true);
  assert.equal(agentButtonVisible({ kind: "lab", status: "preparing" }), false);
});
