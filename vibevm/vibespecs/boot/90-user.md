# User overrides — `devops-quests`

User-owned. `vibe install` / `vibe uninstall` never touch this file.
Delivery rules, quest-authoring pointers, and `dibs` workflow live in `AGENTS.md`;
this file adds VibeVM-specific project conventions.

## Bilingual WAL triggers & wind-down autonomy

- **Wind-down:** `END SESSION`, `WRAP UP`, `CHECKPOINT AND CLOSE`,
  `заверши сессию`, `закрой сессию`.
- **Resume:** `RESUME SESSION`, `RESTORE CONTEXT`, `восстанови сессию`.
- **Autonomy:** never `git push`, merge, tag, or deploy without explicit user
  authorization. Never add AI attribution or contributor trailers.

## Boundary between `vibevm/vibespecs/`, `docs/`, and `dibs`

- `vibevm/vibespecs/` holds living, addressable contracts (`common/PROP-*`,
  `modules/<m>/PROP-*`, `FEAT-*`) and the milestone checkpoint (`WAL.xml`).
- `docs/` holds architecture, installation, release, and quest-authoring guides
  (`docs/ARCHITECTURE.md`, `docs/quest-authoring.md`, etc.). Link to them as
  evidence rather than duplicating prose.
- `dibs` is the canonical task tracker. Keep `WAL.xml` focused on current phase,
  constraints, and the single next action — never mirror the backlog.
- **Parallel worktree rule:** `main` worktree is read-only; every task runs in a
  sibling worktree from `origin/main` and merges via PR. In feature worktrees,
  do **not** edit `vibevm/vibespecs/WAL.xml` (record task progress and handoffs
  in `dibs` instead); update `WAL.xml` only on dedicated milestone/checkpoint PRs.
- **Contract sync rule:** when adding a new user-facing capability or changing
  runtime/curriculum/API invariants, update the corresponding
  `vibevm/vibespecs/modules/<m>/PROP-*.xml` (or `common/PROP-001.xml`) in the
  same PR alongside code and tests.

## Verification gate panel

Before pushing or opening a PR, run the fast local checks from `AGENTS.md`:

- `ruff check .`
- `python scripts/validate_i18n.py`
- `npm test`
- `.venv/bin/python -m pytest -q <tests for the touched areas>`

## Security & hygiene

- Never commit default credentials, personal infrastructure, user databases, logs,
  or private keys.
- Preserve accounts, learner progress, pending briefing hints, Lab files, and
  unrelated Docker resources.
- Native Linux amd64 is the qualified target; do not invent portability claims.
