// The section projects existing levels and progress. Only the normal bay can award a pass.
export function incidentRows({ levels, progress, attempted_levels, run }) {
  const passed = new Set(progress.map((entry) => entry.level));
  return levels
    .filter((level) => level.implemented && level.incident)
    .map((level) => ({
      level,
      passed: passed.has(level.id),
      active: run?.status === "active" && run.level === level.id,
      attempted: attempted_levels.includes(level.id),
    }));
}

export const questions = ["cause", "evidence", "excluded", "containment", "prevention"];

// Only the current briefing and attempt hold drafts. No browser storage or grade API.
export function incidentDraft(review = null) {
  return { review, notes: {}, matched: {}, expanded: false, revealed: false, showHints: false };
}

export function incidentViews({ el, elc, t, block, api, notify }) {
  function context(host, symptom, scope) {
    host.append(elc("strong", "incident.symptom"));
    block(symptom, host);
    host.append(elc("strong", "incident.scope"));
    block(scope, host);
  }

  function list(host, rows, open) {
    if (!rows.length) {
      host.append(el("p", t("incident.empty"), "card"));
      return;
    }
    for (const { level, passed, active, attempted } of rows) {
      const card = el("article", undefined, "card incident-card");
      const status = passed
        ? "map.passed"
        : active
          ? "status.active"
          : attempted
            ? "profile_stats.attempted"
            : "map.not_started";
      card.append(el("span", "#" + level.id + " · " + t(status), "eyebrow"));
      const heading = el("h2");
      block(level.skill, heading);
      card.append(heading);
      context(card, level.story, level.incident.scope);
      const actions = el("div", undefined, "actions");
      const investigate = el("button", t("incident.investigate"), "primary");
      const study = el("button", t("incident.study"));
      investigate.onclick = () => open(level.id, false);
      study.onclick = () => open(level.id, true);
      actions.append(investigate, study);
      card.append(actions);
      host.append(card);
    }
  }

  function source(host, review) {
    const link = elc("a", "incident.source");
    link.href = review.source;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const date = el("time", review.date);
    date.dateTime = review.date;
    host.className = "incident-source";
    host.replaceChildren(el("strong", review.company), " · ", date, " · ", link);
    for (const key of ["model", "limits"]) {
      host.append(elc("h3", "incident." + key));
      block(review[key], host);
    }
  }

  function panel(host, quest, draft, exam, onReveal) {
    const { symptom, scope, review } = quest.incident;
    context(host, symptom, scope);
    if (exam && !review) return;
    const metadata = el("div");
    if (review || draft.review) source(metadata, review || draft.review);
    const notes = el("details", undefined, "incident-notes");
    notes.open = draft.expanded || !!review;
    notes.ontoggle = () => {
      draft.expanded = notes.open;
    };
    notes.append(elc("summary", "incident.reflection"), elc("p", "incident.private", {}, "muted"));
    const fields = new Map();
    for (const key of questions) {
      const label = elc("label", "incident." + key);
      const input = el("textarea");
      input.rows = 2;
      input.autocomplete = "off";
      input.value = draft.notes[key] ?? "";
      input.oninput = () => {
        draft.notes[key] = input.value;
      };
      label.append(input);
      const answer = el("div");
      fields.set(key, answer);
      notes.append(label, answer);
    }
    const reveal = el("button", t(review || draft.review ? "incident.compare" : "incident.reveal"));
    notes.append(reveal);
    host.append(metadata, notes);

    function showAnswers(data) {
      draft.revealed = true;
      for (const [key, answer] of fields) {
        answer.append(elc("strong", "incident.reference"));
        block(data.answers[key], answer);
        const label = elc("label", "incident.matched");
        const match = el("input");
        match.type = "checkbox";
        match.checked = !!draft.matched[key];
        match.onchange = () => {
          draft.matched[key] = match.checked;
        };
        label.prepend(match);
        answer.append(label);
      }
      reveal.remove();
      onReveal?.();
    }

    if (draft.revealed) showAnswers(review || draft.review);
    reveal.onclick = async () => {
      reveal.disabled = true;
      try {
        if (!review && !draft.review) {
          const data = await api("incidents/" + quest.id);
          if (!reveal.isConnected) return;
          draft.review = data;
          source(metadata, data);
        }
        showAnswers(review || draft.review);
        metadata.scrollIntoView({ block: "nearest" });
      } catch (error) {
        reveal.disabled = false;
        notify(error.message);
      }
    };
  }

  return { list, panel };
}
