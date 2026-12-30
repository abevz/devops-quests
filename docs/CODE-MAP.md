# Codebase Map

Quick orientation map for contributors and reviewers: entrypoints, module
boundaries, content layout, and the targeted test matrix. For deep design
details see [ARCHITECTURE.md](ARCHITECTURE.md), [BOUNDARIES.md](BOUNDARIES.md),
[quest-authoring.md](quest-authoring.md), and [RELEASING.md](RELEASING.md).

## Entrypoints

- `devops_quests/__main__.py` → `devops_quests/cli.py`: CLI actions `serve`
  (loopback HTTP/WS server), `reset`, `backup`, `init-admin`.
- `devops_quests/server.py`: `aiohttp` routes, auth/session handling, API
  endpoints for quests, guides, interview drill, and Labs, plus static serving
  of `web/`.
- `dq_check.py`: shared quest-verification helper invoked by `quests/*/check-*.sh`
  inside sandboxes and validated by checker unit tests.

## Backend (`devops_quests/`)

| Area | Key modules | Responsibility |
| --- | --- | --- |
| Catalog & curriculum | `catalog.py`, `i18n.py`, `scoring.py`, `code_translation.py` | Load `levels.yaml`, `quests/`, `locales/`, scoring rules, and localized quest/guide/interview payloads |
| Attempt lifecycle | `engine.py`, `runtime.py`, `terminal.py`, `sandbox_evidence.py` | Start/check/stop quest attempts, PTY WebSocket terminal, sandbox evidence capture |
| Sandbox runtimes | `owned_kind.py`, `platform.py`, `components.py`, `book_components.py`, `book_runtime.py`, `oci.py` | Scoped kind clusters, nested Docker/SSH runtimes, platform services (Gitea/Argo CD/Vault/registry), offline OCI import |
| Labs | `labs.py`, `lab_runtime.py`, `lab_create.py` | Persistent Lab profiles (`labs/profiles.yaml`), Stop/Continue workspace preservation |
| Domain helpers & checks | `admission.py`, `admission_server.py`, `application_sets.py`, `prometheus.py`, `static_pods.py`, `vault_applications.py`, `locking_backend.py`, `locking_fixture.py`, `recovery_fixtures.py` | Curriculum-specific controllers, webhooks, fixtures, and diagnostic helpers |
| Storage & diagnostics | `store.py`, `diagnostics.py`, `release_info.py` | SQLite accounts/progress/hints/state, structured check feedback, release metadata |

## Frontend (`web/`)

- Shell & styles: `web/index.html`, `web/styles.css`, `web/app.js`.
- ES modules (unit-tested with `npm test`): `play.mjs`, `incidents.mjs`, `interview.mjs`,
  `navigation.mjs`, `locale.mjs`, `diagnostics.mjs`, `diagrams.mjs`,
  `markdown.mjs`, `reference.mjs`, `controls.mjs`, `score-preview.mjs`.
- Bundled vendor outputs: `npm run build` compiles `web/terminal.js`,
  `web/markdown-entry.js`, `web/locale.mjs`, and `web/mermaid-entry.js` into
  `web/vendor/`.

## Curriculum, Quests, Labs & Localization

- `levels.yaml`: master catalog of all 132 quests across Kubernetes, Ansible,
  OpenTofu, Platform, and Boss tracks.
- `quests/<NNN>/`: per-quest directory containing `quest.yaml`, `brief.md`,
  `teardown.md`, `setup-*.sh`, `check-*.sh`, and `i18n/{de,en,es,pl,ru}.yaml`.
- `solutions/<NNN>/`: reference solutions executed by the opt-in real-sandbox
  matrix (`DQ_INTEGRATION=1 .venv/bin/python -m pytest tests/test_quests.py -q`).
- `locales/{de,en,es,pl,ru}/`: shared UI and catalog translations (`ui.json`,
  `levels.json`, `interview.json`).
- Guides & Interview metadata: `docs/guide-topics.yaml`,
  `docs/guide-lessons.yaml`, `docs/guide-excerpts.json`,
  `docs/interview-topics.yaml`.
- Labs: `labs/profiles.yaml`, `labs/coverage.yaml`, `labs/images.lock.json`,
  `labs/collections.lock.json`, `labs/examples/`.

## Assets, Locks & Scripts (`scripts/`)

- Pinned locks in repo root: `images.lock.json`, `build-images.lock.json`,
  `images.derived.lock.json`, `tools.lock.json`, `ci-dependencies.lock.json`.
- Asset preparation: `scripts/prepare_assets.py`, `scripts/lab_assets.py`,
  `scripts/asset_cache.py`, `scripts/dependency_assets.py`.
- Validation & hygiene: `scripts/validate_i18n.py`, `scripts/public_hygiene.py`,
  `scripts/guide_excerpts.py`, `scripts/local_security_check.py`.
- Release packaging: `scripts/build_release.py`, `scripts/publish_images.py`,
  `scripts/image_tags.py`.

## Change → Fast Verification Matrix

Always run before pushing:

```sh
ruff check .
.venv/bin/python scripts/validate_i18n.py
npm test
```

Add targeted `pytest` runs based on what changed (full `.venv/bin/python -m pytest -q`
runs in PR CI):

| Touched area | Targeted tests |
| --- | --- |
| Quest `<NNN>` (`quests/<NNN>/`, `levels.yaml`, `solutions/<NNN>/`) | Every file from `grep -rlE '\b0*<N>\b' tests/` + `tests/test_i18n.py tests/test_quest_presentation.py tests/test_stage_check_invariant.py tests/test_*_locale.py` |
| Shared checker (`dq_check.py`) | `tests/test_check_helper.py tests/test_check_helper_remaining.py tests/test_check_failure_output.py tests/test_diagnostic_feedback.py` |
| Backend API / auth / store (`server.py`, `store.py`, `engine.py`) | `tests/test_core.py tests/test_accounts.py tests/test_backup_progress.py tests/test_play_modes.py tests/test_ux_integration.py` |
| [Public incidents](quest-authoring.md#public-incident-template) (catalog, reveal, self-assessment) | `tests/test_public_incidents.py tests/test_curriculum.py tests/test_i18n.py` + `npm test` |
| Runtime / kind / platform / terminal (`runtime.py`, `owned_kind.py`, `platform.py`, `terminal.py`) | `tests/test_runtime_regressions.py tests/test_owned_kind.py tests/test_platform_startup.py tests/test_terminal.py tests/test_security_profile.py` |
| Labs (`labs.py`, `lab_runtime.py`, `labs/`) | `tests/test_labs.py tests/test_lab_runtime.py tests/test_lab_content.py` |
| Guides / Interview / i18n (`locales/`, `docs/guide-*`, `docs/interview-topics.yaml`) | `tests/test_guide.py tests/test_i18n.py tests/test_curriculum.py tests/test_*_locale.py` + `npm test` |
| Frontend (`web/*.mjs`, `web/app.js`, `web/index.html`) | `npm test` (plus `npm run build` if entrypoints/vendor bundles changed) |
| Release / locks / packaging (`scripts/build_release.py`, `*.lock.json`, `pyproject.toml`) | `tests/test_release_contract.py tests/test_release_info.py tests/test_image_tags.py tests/test_dependency_assets.py tests/test_repository_scope.py` |
