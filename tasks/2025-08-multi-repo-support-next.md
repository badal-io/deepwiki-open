# Multi-Repo Support — Phase 2 Task Plan (Follow-ups)

This file tracks the remaining work to complete and harden multi-repo support after the Phase 1 baseline. Each task includes scope, owners, acceptance criteria, and references to concrete files and endpoints.

---

## 0) Current Status (from Phase 1)
- Implemented (baseline):
  - UI: multiple repo inputs in `src/app/page.tsx`; single “Generate Wiki” triggers multi when >1 repo; per-URL config caching maintained.
  - FE proxies: `POST /api/analyze/multi` → `src/app/api/analyze/multi/route.ts`; `GET /api/system/artifacts` → `src/app/api/system/artifacts/route.ts`.
  - System page: `src/app/system/[systemId]/page.tsx` previews `interactions.mmd`, `architecture_system.md`, lists per-repo artifacts.
  - Backend: models, deterministic `systemId`, perf logging, partial-failure flow, system docs dir, endpoints `POST /api/analyze/multi`, `GET /api/system/artifacts`.
  - Cross-repo docs: `detect_cross_repo_interactions` (nodes-only), `generate_interactions_mermaid`, `generate_architecture_system_md`.
  - Prompts: `api/prompts.py` scaffolding with repo-prefixed builders (not yet wired).
  - Enum single-source: `shared/constants/repoTypes.json`, generators `scripts/generate-fe-types.mjs`, `scripts/generate-be-types.py`; scripts added in `package.json`.
  - Tests: `test/test_api_multi_analyze.py` happy path + validations.
- Gaps:
  - No `generate_per_repo_artifacts(...)` pipeline yet; endpoint writes placeholders instead of invoking prompts/analysis.
  - Cross-repo interaction detection lacks HTTP/event/shared-model edge extraction.
  - FE enum can drift; needs to import generated type and remove non-canonical values (e.g., `web`).
  - Optional CI/pre-commit not wired; some build hook warnings remain.

---

## 1) Per-Repo Artifact Pipeline
- Scope: Implement real per-repo artifact generation and wire it into `POST /api/analyze/multi`.
- Files:
  - `api/data_pipeline.py`
  - `api/api.py`
  - `api/prompts.py`
- Tasks:
  1. Implement `generate_per_repo_artifacts(repo: RepoInfo, req: MultiRepoAnalyzeRequest) -> PerRepoArtifacts` to:
     - Prepare DB/storage using existing database/index utilities (reuse current single-repo path; respect include/exclude filters from request).
     - Load transformed docs: `db.get_transformed_data(key='split_and_embed')` or equivalent.
     - Use prompt helpers (see Section 2) and provider/model from request to produce:
       - `architecture_<owner>_<repo>.md`
       - `architecture_<owner>_<repo>.mmd`
       - `function_hierarchy_<owner>_<repo>.json`
       - `function_summaries_<owner>_<repo>.json`
       - `stakeholders_<owner>_<repo>.json`
       - `business-logic_<owner>_<repo>.json`
     - Persist under `~/.adalflow/systemdocs/system_<systemId>/`.
     - Return `PerRepoArtifacts` with absolute paths.
  2. Replace placeholder writes in `analyze_multiple_repos` with calls to `generate_per_repo_artifacts`.
  3. Preserve deterministic logging and timings per repo.
- Acceptance Criteria:
  - Endpoint `POST /api/analyze/multi` writes all per-repo artifacts for each valid repo input.
  - Returned `per_repo[]` contains correct absolute file paths.
  - Unit tests cover the function and verify file creation for a minimal fixture repo (can mock LLM calls).

---

## 2) Prompt Builders Wiring & ID Conventions
- Scope: Wire `api/prompts.py` builders into the pipeline; enforce repo-prefixed IDs.
- Files: `api/prompts.py`, `api/data_pipeline.py`.
- Tasks:
  - Implement builders:
    - `build_summarize_architecture_prompt(...)`
    - `build_function_hierarchy_prompt(...)`
    - `build_function_summaries_prompt(...)`
    - `build_stakeholders_prompt(...)`
    - `build_business_logic_prompt(...)`
  - Ensure IDs are formatted as `<repoType>:<owner>/<repo>::<filePath>#<symbol>` in hierarchy/summaries.
  - Support `language` for section headers and summaries.
- Acceptance Criteria:
  - Generated JSONs include prefixed IDs; architecture MD includes a “Cross-Repo Relationships” section scaffold.
  - Unit tests assert ID format and presence of required sections.

---

## 3) Cross-Repo Interaction Enrichment
- Scope: Detect edges (HTTP, RPC, events) and shared models across repos; populate `IntegrationMap`.
- Files: `api/data_pipeline.py`.
- Tasks:
  - Parse client calls: `fetch`, `axios`, Python `requests`, etc.; capture method, URL/path, and evidence (file + line).
  - Parse server routes: FastAPI/Starlette (`@app.get/post`, `APIRouter`), Express/Koa (`app.get/post`), Next.js API routes, etc.
  - Detect events: Kafka/Redpanda, Redis pub/sub, AMQP clients; mark producers/consumers.
  - Detect shared models: identical or near-identical schema/type names across repos (simple heuristic first).
  - Populate `integration_map.json` with `nodes`, `edges`, `shared_models`, `events` including evidence.
  - Improve `generate_interactions_mermaid` to produce sequence diagrams for top edges.
- Acceptance Criteria:
  - For synthetic fixtures (FE calling BE endpoints), edges are detected with correct direction and evidence.
  - System page renders a non-empty `interactions.mmd` reflecting detected edges.

---

## 4) FE Enum Single-Source Enforcement
- Scope: Remove local enum drift and import generated type.
- Files: `src/app/api/analyze/multi/route.ts`, `scripts/generate-fe-types.mjs`, `package.json`.
- Tasks:
  - Import `RepoType` from `src/types/generated/repoTypes.ts` in all FE code paths using repo types.
  - Remove non-canonical values (e.g., `web`).
  - Ensure `npm run gen:types` runs in local dev and CI.
- Acceptance Criteria:
  - Type-check passes; no occurrences of hardcoded repo type unions in FE.
  - Tests compile with generated types present.

---

## 5) System Page UX Polish
- Scope: Improve error/partial-success display and previews.
- Files: `src/app/system/[systemId]/page.tsx`.
- Tasks:
  - Show banner if response included `partial: true` or `errors.length > 0`.
  - Add copy/download buttons for each artifact.
  - Handle missing files gracefully with inline warnings.
- Acceptance Criteria:
  - Page remains functional when some per-repo artifacts are missing; users can download available artifacts.

---

## 6) Backend Endpoint Hardening
- Scope: Stability, previews, limits.
- Files: `api/api.py`.
- Tasks:
  - `GET /api/system/artifacts`: add preview size caps, MIME hints, and last-modified timestamps.
  - Validate repo inputs: allowable URL schemes, owner/repo patterns; safe local paths.
  - Return `400` if all repos fail; include `systemId` consistently.
- Acceptance Criteria:
  - Endpoint validated by tests for empty/invalid inputs and preview limits.

---

## 7) CI and Pre-commit
- Scope: Add safeguards to prevent drift and regressions.
- Files: `.github/workflows/ci.yml` (NEW), `.pre-commit-config.yaml` (NEW).
- Tasks:
  - CI: matrix (Node + Python). Steps: install, `npm run gen:types`, `npm run -s build`, `pytest -q`.
  - Pre-commit: run generators, lint (ESLint + Python), format check, and unit tests (fast subset).
- Acceptance Criteria:
  - CI green on main and PRs; pre-commit blocks enum drift and lint errors locally.

---

## 8) Logging, Observability, and Performance
- Scope: Structured logs and timing.
- Files: `api/logging_config.py`, `api/api.py`.
- Tasks:
  - Add correlation IDs (`systemId`) to all logs.
  - Record per-repo and total durations; include counts (files, tokens if known).
  - Optional: flag to run repo analyses in parallel with a max concurrency setting.
- Acceptance Criteria:
  - Logs contain structured fields; optional parallelism behind a safe flag.

---

## 9) Documentation
- Scope: User and contributor docs.
- Files: `README.md`, `README.*.md`.
- Tasks:
  - Document multi-repo flow, endpoints, environment variables, and artifact locations.
  - Provide example `curl` for `POST /api/analyze/multi` and screenshots of the system page.
- Acceptance Criteria:
  - New users can run a two-repo example end-to-end using docs alone.

---

## 10) Test Plan Expansion
- Scope: Unit + integration coverage.
- Files: `test/`.
- Tasks:
  - Extend `test/test_api_multi_analyze.py` to verify generated files and previews for multiple repos.
  - Add tests for `generate_per_repo_artifacts` (mock LLM) and cross-repo detection on fixtures.
  - Golden tests for `interactions.mmd` and `integration_map.json` on a tiny fixture.
- Acceptance Criteria:
  - Tests pass locally and in CI; coverage meaningfully increases for new paths.

---

## 11) Stretch (Post-MVP)
- Richer sequence diagrams with lifelines and grouped interactions.
- Caching of prompt outputs by content hash to avoid rework.

---

## Commands & Scripts
- Generate types:
```bash
npm run gen:types
```
- Run tests:
```bash
pytest -q
```
- Build FE:
```bash
npm run build
```

---

## Tracking
- Owners: assign per task in PRs.
- Priority order: 1 → 2 → 3 → 4 → 6 → 5 → 7 → 8 → 9 → 10.
- Milestone: Phase 2 complete when Tasks 1–4 and 6 are done with tests; Phase 3 (stretch) optional.
