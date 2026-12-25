import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const script = readFileSync(new URL("../web/theme.js", import.meta.url), "utf8");
const choices = ["light", "dark", "syntax-dark", "syntax-light"];

function boot(saved, blocked = false) {
  const values = new Map([["dq-theme", saved]]);
  const root = { dataset: {} };
  const window = {};
  const system = new EventTarget();
  system.matches = true;
  runInNewContext(script, {
    window,
    document: { documentElement: root },
    matchMedia: () => system,
    getComputedStyle: () => ({
      colorScheme: root.dataset.theme === "syntax-dark" ? "dark" : "light",
      getPropertyValue: (key) => key,
    }),
    get localStorage() {
      if (blocked) throw new Error("storage disabled");
      return { getItem: (key) => values.get(key), setItem: (key, value) => values.set(key, value) };
    },
  });
  return { theme: window.DQTheme, root, system, values };
}

test("all four explicit themes survive reload and override OS changes", () => {
  for (const choice of choices) {
    const { theme, values } = boot(null);
    assert.deepEqual([...theme.choices], choices);
    theme.select(choice);
    assert.equal(values.get("dq-theme"), choice);
    const { root, system } = boot(values.get("dq-theme"));
    assert.equal(root.dataset.theme, choice);
    system.matches = false;
    system.dispatchEvent(new Event("change"));
    assert.equal(root.dataset.theme, choice);
  }
});

test("system, missing and invalid preferences follow the OS until an explicit selection", () => {
  for (const saved of ["system", null, "unknown"]) {
    const { theme, root, system, values } = boot(saved);
    assert.equal(root.dataset.theme, "dark");
    assert.equal(values.get("dq-theme"), saved);
    system.matches = false;
    system.dispatchEvent(new Event("change"));
    assert.equal(root.dataset.theme, "light");
    theme.select("light");
    system.matches = true;
    system.dispatchEvent(new Event("change"));
    assert.equal(root.dataset.theme, "light");
  }
});

test("blocked storage still allows in-memory switching and terminal palette updates", () => {
  const { theme, root } = boot(null, true);
  let options;
  theme.onchange = () => (options = theme.terminalOptions());
  for (const choice of ["syntax-dark", "syntax-light", "light", "dark"]) {
    theme.select(choice);
    assert.equal(root.dataset.theme, choice);
    if (choice.startsWith("syntax-")) {
      assert.equal(options.minimumContrastRatio, 4.5);
      assert.equal(options.theme.background, "--bg");
      assert.equal(options.theme.foreground, "--fg");
      assert.equal(options.theme.cursor, "--link");
      assert.equal(options.theme.cyan, "--aqua");
      assert.equal(options.theme.black, choice === "syntax-dark" ? "--surface" : "--fg");
    } else {
      assert.equal(options.minimumContrastRatio, 1);
      assert.equal(options.theme.background, "#282828");
      assert.equal(options.theme.foreground, "#d4be98");
      assert.equal(options.theme.cursor, "#a9b665");
    }
  }
});
