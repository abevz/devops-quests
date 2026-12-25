// Classic script in <head>: resolve the palette before CSS and the async locale catalog.
window.DQTheme = (() => {
  const choices = ["light", "dark", "syntax-dark", "syntax-light"];
  const system = matchMedia("(prefers-color-scheme: dark)");
  let mode = "system";
  try {
    const saved = localStorage.getItem("dq-theme");
    if (choices.includes(saved)) mode = saved;
  } catch {
    // Storage can be disabled. Keep the current preference in memory.
  }

  // Both original themes use the same dark terminal.
  const classic = {
    background: "#282828",
    foreground: "#d4be98",
    cursor: "#a9b665",
    selectionBackground: "#504945",
    black: "#32302f",
    red: "#ea6962",
    green: "#a9b665",
    yellow: "#d8a657",
    blue: "#7daea3",
    magenta: "#d3869b",
    cyan: "#89b482",
    white: "#d4be98",
  };

  function terminalOptions() {
    const root = document.documentElement;
    if (!root.dataset.theme.startsWith("syntax-")) return { minimumContrastRatio: 1, theme: classic };
    const style = getComputedStyle(root);
    const color = (name) => style.getPropertyValue("--" + name).trim();
    const dark = style.colorScheme === "dark";
    return {
      minimumContrastRatio: 4.5,
      theme: {
        background: color("bg"),
        foreground: color("fg"),
        cursor: color("link"),
        cursorAccent: color("bg"),
        selectionBackground: color("accent") + "55",
        black: dark ? color("surface") : color("fg"),
        red: color("red"),
        green: color("green"),
        yellow: color("accent"),
        blue: color("blue"),
        magenta: color("purple"),
        cyan: color("aqua"),
        white: dark ? color("fg") : color("surface"),
        brightBlack: color("muted"),
        brightRed: dark ? "#fb917b" : "#992e22",
        brightGreen: dark ? "#c1d675" : "#555c09",
        brightYellow: color("link"),
        brightBlue: dark ? "#97c9de" : "#24576c",
        brightMagenta: dark ? "#eda3b7" : "#764363",
        brightCyan: dark ? "#99daca" : "#266354",
        brightWhite: dark ? "#fff1cf" : "#fff8db",
      },
    };
  }

  function apply() {
    document.documentElement.dataset.theme = mode === "system" ? (system.matches ? "dark" : "light") : mode;
    theme.onchange?.();
  }
  const theme = {
    choices,
    terminalOptions,
    get mode() {
      return mode;
    },
    select(choice) {
      if (!choices.includes(choice)) return;
      mode = choice;
      try {
        localStorage.setItem("dq-theme", choice);
      } catch {
        // The menu still works for this page.
      }
      apply();
    },
  };
  apply();
  system.addEventListener("change", () => {
    if (mode === "system") apply();
  });
  return theme;
})();
