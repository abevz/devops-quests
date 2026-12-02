# Project boot snippet — `devops-quests`

User-owned. `vibe install` / `vibe uninstall` never touch this file.

## About this project

`devops-quests` is a self-hosted DevOps incident-practice platform for native
Linux x86_64 with Docker Engine/Compose v2. It ships 130 quests across
Kubernetes, Ansible, OpenTofu, Platform (GitOps/Vault/registries), and Boss
tracks, plus 29 Guides, five persistent Lab profiles, an Interview drill, and
reference solutions (`solutions/`). Learner attempts run inside offline,
scoped Docker/kind/SSH sandboxes with server-side goal checks; all UI and
curriculum texts are localized under `locales/` and validated in CI.

## Session boot sequence

Every AI session starts here. In order:
1. Read every file in `vibevm/vibespecs/boot/` in filename order.
2. Read `vibevm/vibespecs/WAL.xml` — current project state (checkpoint, not
   history log).
3. Read the relevant PROP/FEAT documents under `vibevm/vibespecs/common/` and
   `vibevm/vibespecs/modules/` for the task at hand.
4. Only then begin work.

If `vibevm/vibespecs/WAL.xml` is older than 24 hours, verify the state with the
user before doing destructive work.

## Memory layers

- **Head** (human): persistent but private.
- **WAL** (`vibevm/vibespecs/WAL.xml`, or `WAL.md` beside it in a
  Markdown-lane project): volatile, rewritten at milestones, current state only.
- **Spec** (the other files under `vibevm/vibespecs/` — `common/` and
  `modules/`): stable decisions, addressable via
  `spec://<module>/<doc>#<section>` URIs.
- **Code** (`devops_quests/`, `web/`, `quests/`, `locales/`, `tests/`): artefacts.

Information flows top-down. When code changes first, reconcile up with a
Sync-from-Code proposal before rewriting code back to spec.

## Conflict resolution

Priority: **Human > Spec > Tests > Code.** When the AI believes the spec is
wrong, add a `<!-- REVIEW: … -->` marker, implement what the spec says, and
surface the disagreement in the end-of-session report.
