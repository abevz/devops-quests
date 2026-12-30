import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { incidentDraft, incidentRows, incidentViews, questions } from "../web/incidents.mjs";

const incident = { symptom: "Updates are late", scope: "Preserve the queue" };
const level = { id: 131, skill: "Display", story: incident.symptom, implemented: true, incident };
const review = {
  company: "Example Transit",
  date: "2024-02-29",
  source: "https://example.org/report",
  model: "One queue",
  limits: "Constant traffic",
  answers: Object.fromEntries(questions.map((key) => [key, "example " + key])),
};

function view() {
  const elements = [];
  const calls = [];
  function el(tag, text) {
    const node = {
      tag,
      text,
      isConnected: true,
      children: [],
      append(...items) {
        this.children.push(...items);
      },
      prepend(...items) {
        this.children.unshift(...items);
      },
      replaceChildren(...items) {
        this.children = items;
      },
      remove() {
        this.isConnected = false;
      },
      scrollIntoView() {},
    };
    elements.push(node);
    return node;
  }
  return {
    ...incidentViews({
      el,
      elc: el,
      t: (key) => key,
      block: (text, host) => host.append(el("p", text)),
      api: async (...args) => {
        calls.push(args);
        return review;
      },
      notify: assert.fail,
    }),
    host: el("section"),
    find: (tag) => elements.filter((item) => item.tag === tag && item.isConnected),
    calls,
  };
}

test("incident catalog is a projection of playable IDs and technical progress", () => {
  const state = {
    levels: [
      { id: 1, implemented: true },
      { ...level, id: 132, implemented: false },
    ],
    progress: [{ level: 1 }],
    attempted_levels: [1, 131],
  };
  const page = view();
  page.list(page.host, incidentRows(state));
  assert.equal(page.find("p")[0].text, "incident.empty");
  assert.equal(page.find("button").length, 0);
  state.levels.push(level);
  state.run = { level: 131, status: "active" };
  assert.deepEqual(incidentRows(state), [{ level, passed: false, attempted: true, active: true }]);
  state.progress.push({ level: 131 });
  const entries = [];
  page.list(page.host, incidentRows(state), (...args) => entries.push(args));
  assert.match(page.find("span")[0].text, /map.passed/);
  assert.equal(page.find("a").length, 0);
  for (const button of page.find("button")) button.onclick();
  assert.deepEqual(entries, [
    [131, false],
    [131, true],
  ]);
});

test("investigation collects five local answers before a read-only reveal", async () => {
  const page = view();
  const draft = incidentDraft();
  const quest = { id: 131, incident };
  page.panel(page.host, quest, draft, false);
  assert.deepEqual(
    page
      .find("p")
      .slice(0, 2)
      .map((p) => p.text),
    [incident.symptom, incident.scope],
  );
  assert.deepEqual(page.calls, []);
  assert.equal(page.find("a").length, 0);
  assert.equal(page.find("input").length, 0);
  assert.equal(page.find("textarea").length, 5);
  for (const [i, field] of page.find("textarea").entries()) {
    field.value = "private " + i;
    field.oninput();
  }
  await page.find("button")[0].onclick();
  assert.deepEqual(page.calls, [["incidents/131"]]);
  assert.equal(page.find("a")[0].href, review.source);
  assert.equal(page.find("input").length, 5);
  const mark = page.find("input")[0];
  mark.checked = true;
  mark.onchange();
  const translated = view();
  translated.panel(translated.host, quest, draft, false);
  assert.equal(translated.find("textarea")[4].value, "private 4");
  assert.equal(translated.find("input")[0].checked, true);
  assert.deepEqual(translated.calls, []);
  assert.deepEqual(incidentDraft().notes, {});
});

test("study and final cards show provenance before comparison, exams hide it while active", async () => {
  for (const passed of [false, true]) {
    const page = view();
    const quest = { id: 131, incident: passed ? { ...incident, review } : incident };
    const draft = incidentDraft(passed ? null : review);
    let shown = 0;
    page.panel(page.host, quest, draft, passed, () => shown++);
    assert.equal(page.find("a")[0].href, review.source);
    assert.equal(page.find("time")[0].dateTime, review.date);
    assert.ok(page.find("strong").some((item) => item.text === review.company));
    const text = () => page.find("p").map((item) => item.text);
    assert.ok(text().includes(review.model) && text().includes(review.limits));
    assert.ok(!text().includes(review.answers.cause));
    assert.equal(shown, 0);
    await page.find("button")[0].onclick();
    assert.equal(shown, 1);
    assert.ok(Object.values(review.answers).every((answer) => text().includes(answer)));
    assert.deepEqual(page.calls, []);
  }
  const exam = view();
  exam.panel(exam.host, { id: 131, incident }, incidentDraft(), true);
  assert.equal(exam.find("button").length, 0);
  assert.equal(exam.find("a").length, 0);
});

test("all five prompts are localized", () => {
  assert.deepEqual(questions, ["cause", "evidence", "excluded", "containment", "prevention"]);
  for (const lang of ["en", "ru", "pl", "de", "es"]) {
    const ui = JSON.parse(readFileSync(new URL(`../locales/${lang}/ui.json`, import.meta.url)));
    for (const key of questions) assert.ok(ui["incident." + key]?.trim(), lang + ": " + key);
  }
});
