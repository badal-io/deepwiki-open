# Multi-Repo Support & Cross-Repo Docs — Task Plan

This plan extends deepwiki-open from single-repo analysis to multi-repo analysis with shared, cross-repo system documentation. It is ordered for implementation, with precise file paths, function names, data models, and testing.

## 0) Scope Overview
- Add UI for multiple repo inputs and submit as an array.
- Backend endpoint to accept multiple repos, run per-repo analysis sequentially, cache artifacts, and generate combined system docs.
- Prompt pipeline updates to tag outputs with repo names and generate cross-repo relationships.
- New integration artifacts: per-repo and system-level, persisted to cache on disk.

---

## 1) UI Changes (Next.js)

### 1.1 Home page inputs
- File: `src/app/page.tsx`
  - Replace single `repositoryInput: string` with `repoInputs: { value: string; id: string }[]`.
    - New state: `const [repoInputs, setRepoInputs] = useState([{ id: nanoid(), value: '' }]);`
    - New helpers:
      - `addRepoInput(): void`
      - `removeRepoInput(id: string): void`
      - `updateRepoInput(id: string, value: string): void`
  - New validator: `validateRepoInputs(inputs: string[]): { ok: boolean; errors: string[] }` (reuse `parseRepositoryInput` per entry; ensure not empty; allow GitHub/GitLab/Bitbucket/local path).
  - Update config caching `REPO_CONFIG_CACHE_KEY` to support multiple keys (already map by URL). Keep per-URL entries; no change in storage format.
  - New submit handler: `handleGenerateSystemDocs()`
    - Build `repos` array using `parseRepositoryInput` for each.
    - Include tokens and filters per repo when available; otherwise fallback to global selections.
    - POST to new front-end route `POST /api/analyze/multi` with body `MultiRepoAnalyzeProxyRequest`.
    - On success, navigate to new system docs page `/system/[systemId]?ids=${encodeURIComponent(systemId)}` or include params for language/provider/model.

- UI controls
  - Add "Add another repo" button → calls `addRepoInput()`.
  - Add "Remove" for each row → calls `removeRepoInput(id)`.
  - Disable submit while loading; show per-field errors.

- Minor: Add import `nanoid` from `nanoid`. Update labels to indicate multiple inputs are supported.

### 1.2 New System Docs Page
- File: `src/app/system/[systemId]/page.tsx` (NEW)
  - Responsibilities: fetch combined artifacts from backend by `systemId`, render:
    - `architecture_system.md` via `Markdown` component
    - `interactions.mmd` via `Mermaid` component
    - Table linking per-repo docs (download links to backend endpoints for each generated artifact)
  - Query backend with `GET /api/system/docs?systemId=...` (NEW backend route) or reuse a single `GET /api/system/artifacts` returning the payload.

### 1.3 API proxy route (frontend)
- File: `src/app/api/analyze/multi/route.ts` (NEW)
  - Proxies to backend `POST ${TARGET_SERVER_BASE_URL}/api/analyze/multi`.
  - Request body passes through; return JSON with `systemId` and artifact paths/URLs.

---

## 2) Backend API (FastAPI)

### 2.1 Data models
- File: `api/api.py`
  - Add Pydantic models:
    - `class RepoInput(RepoInfo)`: reuse `RepoInfo` (already defined) for list items.
    - `class MultiRepoAnalyzeRequest(BaseModel)`:
      - `repos: List[RepoInfo]`
      - `language: str = 'en'`
      - `provider: str = 'google'`
      - `model: Optional[str] = None`
      - `excluded_dirs: Optional[str] = None`
      - `excluded_files: Optional[str] = None`
      - `included_dirs: Optional[str] = None`
      - `included_files: Optional[str] = None`
    - `class PerRepoArtifacts(BaseModel)`:
      - `owner: str; repo: str; repo_type: str`
      - `architecture_md_path: str`
      - `architecture_mmd_path: str`
      - `function_hierarchy_json_path: str`
      - `function_summaries_json_path: str`
      - `stakeholders_json_path: str`
      - `business_logic_json_path: str`
    - `class IntegrationMap(BaseModel)`:
      - `nodes: List[Dict[str, Any]]`
      - `edges: List[Dict[str, Any]]`
      - `apis: List[Dict[str, Any]]`  # detected REST/RPC
      - `events: List[Dict[str, Any]]` # pub/sub or queues
      - `shared_models: List[Dict[str, Any]]` # DTOs/schemas used by >1 repo
    - `class SystemArtifacts(BaseModel)`:
      - `integration_map_path: str`
      - `interactions_mmd_path: str`
      - `architecture_system_md_path: str`
    - `class MultiRepoAnalyzeResponse(BaseModel)`:
      - `systemId: str`
      - `per_repo: List[PerRepoArtifacts]`
      - `system: SystemArtifacts`

### 2.2 New endpoints
- File: `api/api.py`
  - Add:
    - `@app.post('/api/analyze/multi', response_model=MultiRepoAnalyzeResponse)` → `analyze_multiple_repos(req: MultiRepoAnalyzeRequest)`
      - Generates a deterministic `systemId` from ordered repo list (e.g., SHA256 of `type|owner|repo` lines + language).
      - For each repo sequentially:
        - Call `generate_per_repo_artifacts(repo, req)` (NEW in `api/data_pipeline.py`).
      - After all repos:
        - Call `detect_cross_repo_interactions(per_repo_artifacts)` (NEW) → `IntegrationMap`.
        - Call `generate_system_docs(systemId, per_repo_artifacts, integration_map)` (NEW) to persist:
          - `integration_map.json`
          - `interactions.mmd`
          - `architecture_system.md`
      - Return paths and `systemId`.
    - `@app.get('/api/system/artifacts')` → `get_system_artifacts(systemId: str)`
      - Returns a JSON index of artifact file paths and light content preview (first N chars), to power the system page.

### 2.3 Cache and paths
- File: `api/api.py`
  - Extend cache pathing:
    - Keep existing `WIKI_CACHE_DIR = ~/.adalflow/wikicache`.
    - New: `SYSTEM_DOCS_DIR = os.path.join(get_adalflow_default_root_path(), 'systemdocs')` with subfolder `system_{systemId}`.
  - Helper functions (NEW in `api/api.py` or `api/data_pipeline.py`):
    - `get_system_dir(systemId: str) -> str`
    - `write_text(path: str, content: str) -> str`

---

## 3) Data Pipeline & Analysis Functions (Python)

### 3.1 Per-repo artifact generation
- File: `api/data_pipeline.py`
  - New functions:
    - `def generate_per_repo_artifacts(repo: RepoInfo, req: MultiRepoAnalyzeRequest) -> PerRepoArtifacts:`
      - Steps:
        1) Use `DatabaseManager.prepare_database(repo.repoUrl or assembled URL, repo.type, repo.token, is_ollama_embedder=None, excluded/included filters from req)`.
        2) `documents = db.get_transformed_data(key='split_and_embed')` (load via `prepare_db_index` if already exists).
        3) Run summarization prompts (NEW helpers below) using the selected provider/model on document slices via `RAG` or direct client calls:
           - `generate_architecture_md(repo, documents)` → returns markdown → save to `architecture_<owner>_<repo>.md`.
           - `generate_architecture_mmd(repo, documents)` → mermaid architecture diagram (.mmd).
           - `generate_function_hierarchy_json(repo, documents)` → hierarchical JSON of functions/classes/modules.
           - `generate_function_summaries_json(repo, documents)` → map of `functionId_with_repo_prefix` to summary/params/returns/usages.
           - `identify_stakeholders_json(repo, documents)` → roles/emails/teams from code owners, configs, READMEs.
           - `extract_business_logic_json(repo, documents)` → key business rules and invariants (by file and function).
        4) Persist all in a per-system directory (or per-repo if run standalone).
        5) Return `PerRepoArtifacts` with paths.

  - Helper prompt functions (NEW, can live in `api/data_pipeline.py` or `api/prompts.py`):
    - `build_repo_prefix(repo: RepoInfo) -> str` returns `f"{repo.type}:{repo.owner}/{repo.repo}"` used to prefix IDs.
    - `summarize_architecture_prompt(...)`
    - `function_hierarchy_prompt(...)`
    - `function_summaries_prompt(...)`
    - `stakeholders_prompt(...)`
    - `business_logic_prompt(...)`
  - Implementation note: reuse `RAG` for retrieval context per prompt; for deterministic batch, avoid streaming and assemble final strings, using existing providers in `api/*_client.py` or `google.generativeai`.

### 3.2 Cross-repo detection and system docs
- File: `api/data_pipeline.py`
  - New functions:
    - `def detect_cross_repo_interactions(per_repo: List[PerRepoArtifacts]) -> IntegrationMap:`
      - Load each repo’s `function_summaries` and scan source files to detect:
        - HTTP calls: `fetch(…)`, `axios.*(…)`, Python `requests.*(…)`, `fastapi`/`express` route definitions.
        - Event usage: `publish`, `consume`, `on('event')`, Kafka/Redis/AMQP client usage.
        - Shared schema names by exact match or near-duplicate struct/interface/class names.
      - Optionally call Firecrawl (MCP) to augment traces across repos (see Tooling section below). Merge results.
      - Output nodes (repos and key services), edges with type (REST, RPC, Event), request/response shapes (if derivable), and evidence locations (file paths, line ranges).
    - `def generate_interactions_mermaid(integration_map: IntegrationMap) -> str:`
      - Produce system `sequenceDiagram` and/or `graph TD` representation.
    - `def generate_architecture_system_md(systemId: str, per_repo: List[PerRepoArtifacts], integration_map: IntegrationMap) -> str:`
      - Overview, list of repos, integration points, links to per-repo docs; embed a Mermaid snippet.

### 3.3 Writing artifacts
- File: `api/data_pipeline.py`
  - New helpers:
    - `def ensure_system_dir(systemId: str) -> str` → `${SYSTEM_DOCS_DIR}/system_${systemId}` (create if not exists).
    - `def write_system_artifacts(systemId: str, per_repo: List[PerRepoArtifacts], integration_map: IntegrationMap) -> SystemArtifacts`
      - Files (naming):
        - `integration_map.json`
        - `interactions.mmd`
        - `architecture_system.md`

---

## 4) Prompt Pipeline Updates

### 4.1 Repo-tagged IDs and headers
- Ensure every function/class/module ID in generated artifacts is prefixed with the repo:
  - ID format: `<repoType>:<owner>/<repo>::<filePath>#<symbol>`
  - Applies to `function_hierarchy_*.json` and `function_summaries_*.json`, and section headers in `architecture_*.md`.

### 4.2 Cross-repo relationship sections
- For each per-repo `architecture_*.md`, add a section:
  - `## Cross-Repo Relationships`
    - Outbound calls: endpoints or events produced.
    - Inbound calls: endpoints or events consumed.
    - Shared models: list and where referenced.

### 4.3 New prompt helpers (proposed signatures)
- File: `api/prompts.py` (NEW)
  - `def build_summarize_architecture_prompt(repo_prefix: str, files_excerpt: str, language: str) -> str`
  - `def build_function_hierarchy_prompt(repo_prefix: str, files_excerpt: str, language: str) -> str`
  - `def build_function_summaries_prompt(repo_prefix: str, files_excerpt: str, language: str) -> str`
  - `def build_stakeholders_prompt(repo_prefix: str, files_excerpt: str, language: str) -> str`
  - `def build_business_logic_prompt(repo_prefix: str, files_excerpt: str, language: str) -> str`

---

---

## 6) New/Updated Files & Functions Map

### Frontend
- Edit `src/app/page.tsx`
  - Added: `repoInputs`, `addRepoInput`, `removeRepoInput`, `updateRepoInput`, `validateRepoInputs`
  - Behavior: single "Generate Wiki" handles single repo (existing modal flow) and multi-repo (directly invokes multi analyze)
- Add `src/app/api/analyze/multi/route.ts`
  - Types: `RepoType`, `RepoInput`, `MultiRepoAnalyzeProxyRequest`
  - Proxies `POST /api/analyze/multi`
- Add `src/app/api/system/artifacts/route.ts`
  - Proxies `GET /api/system/artifacts?systemId=...`
- Add `src/app/system/[systemId]/page.tsx`
  - Renders previews for `architecture_system.md` and `interactions.mmd`
  - Lists per-repo artifact paths
- Update `src/messages/en.json`
  - Added keys: `home.multiRepoTitle`, `home.generateSystemDocs` (kept for potential reuse), `common.addAnother`

### Backend
- Edit `api/api.py`
  - Models: `MultiRepoAnalyzeRequest`, `PerRepoArtifacts`, `SystemArtifacts`, `AnalysisError`, `MultiRepoAnalyzeResponse`
  - Helpers: `SYSTEM_DOCS_DIR`, `compute_system_id(repos, language)`, `get_system_dir(system_id)`, `write_text(path, content)`
  - Endpoints:
    - `POST /api/analyze/multi` → `analyze_multiple_repos`
    - `GET /api/system/artifacts` → `get_system_artifacts`
- Edit `api/data_pipeline.py`
  - New functions: `detect_cross_repo_interactions(per_repo)`, `generate_interactions_mermaid(integration_map)`, `generate_architecture_system_md(system_id, per_repo, integration_map)`
- Add `api/prompts.py`
  - New prompt builders: `build_repo_prefix`, `build_summarize_architecture_prompt`, `build_function_hierarchy_prompt`, `build_function_summaries_prompt`, `build_stakeholders_prompt`, `build_business_logic_prompt`

---

## 7) Integration Points (Where FE calls BE; where BE merges)

- Frontend → Backend
  - `src/app/api/analyze/multi/route.ts` → `POST /api/analyze/multi`
  - `src/app/system/[systemId]/page.tsx` → `GET /api/system/artifacts?systemId=...`
- Backend Merge
  - `analyze_multiple_repos` (FastAPI) loops repos, calls `generate_per_repo_artifacts` per repo, then merges with `detect_cross_repo_interactions` and `write_system_artifacts`.

---

## 8) Artifact Naming & Locations

- Base folder (per repo caches remain unchanged): `~/.adalflow/wikicache` (existing)
- New system folder: `~/.adalflow/systemdocs/system_<systemId>/`
  - Per-repo:
    - `architecture_<owner>_<repo>.md`
    - `architecture_<owner>_<repo>.mmd`
    - `function_hierarchy_<owner>_<repo>.json`
    - `function_summaries_<owner>_<repo>.json`
    - `stakeholders_<owner>_<repo>.json`
    - `business-logic_<owner>_<repo>.json`
  - System:
    - `integration_map.json`
    - `interactions.mmd`
    - `architecture_system.md`

---

## 9) Worked Example Integration

### Scenario
- Repo A (Frontend, Next.js) calls Backend endpoints `/api/users` and `/api/orders`.
- Repo B (Backend, FastAPI/Express) serves those endpoints and uses models `User`, `Order`.

### Sequential Steps (End-to-End)
1) Frontend collects multiple inputs
   - User enters 2 repos (A and B) on `src/app/page.tsx`.
   - When more than one non-empty row exists, clicking "Generate Wiki" triggers `handleGenerateSystemDocs()`.
2) Frontend proxy forwards request
   - `POST /api/analyze/multi` (frontend route) forwards payload to backend:
```json
{
  "repos": [
    { "owner": "org", "repo": "frontend", "type": "github", "token": null, "repoUrl": "https://github.com/org/frontend" },
    { "owner": "org", "repo": "backend",  "type": "github", "token": null, "repoUrl": "https://github.com/org/backend" }
  ],
  "language": "en",
  "provider": "google",
  "model": null,
  "excluded_dirs": null,
  "excluded_files": null,
  "included_dirs": null,
  "included_files": null
}
```
3) Backend computes systemId and runs per-repo sequentially
   - `compute_system_id()` deterministically sorts and hashes to derive `systemId`.
   - For each repo (A then B):
     - Prepare repo storage and DB (when integrated with embeddings) and write per-repo artifacts:
       - `architecture_org_frontend.md`, `architecture_org_frontend.mmd`
       - `function_hierarchy_org_frontend.json`, `function_summaries_org_frontend.json`
       - `stakeholders_org_frontend.json`, `business-logic_org_frontend.json`
     - Repeat for backend.
   - Accumulate `errors` if any repo fails; continue processing others.
4) Backend generates system artifacts
   - `detect_cross_repo_interactions(per_repo)` produces `integration_map.json` with nodes and edges (edges empty in minimal scaffolding; to be enriched by HTTP/event detection).
   - `generate_interactions_mermaid()` renders `interactions.mmd`.
   - `generate_architecture_system_md()` writes `architecture_system.md` with a summary and integration points.
5) Backend responds
   - Returns 200 with:
```json
{
  "systemId": "<id>",
  "per_repo": [ { "owner": "org", "repo": "frontend", ... }, { "owner": "org", "repo": "backend", ... } ],
  "system": {
    "integration_map_path": "~/.adalflow/systemdocs/system_<id>/integration_map.json",
    "interactions_mmd_path": "~/.adalflow/systemdocs/system_<id>/interactions.mmd",
    "architecture_system_md_path": "~/.adalflow/systemdocs/system_<id>/architecture_system.md"
  },
  "partial": false,
  "errors": []
}
```
   - If all repos fail: respond 400 with `{ systemId, partial: false, errors }`.
6) Frontend navigates and renders system page
   - Navigates to `/system/<systemId>`.
   - The system page calls `GET /api/system/artifacts?systemId=<id>` and renders:
     - Mermaid preview from `interactions.mmd`.
     - Markdown from `architecture_system.md`.
     - A table of per-repo artifact paths.

### Expected generated snippets
- `integration_map.json` (excerpt)
{
  "nodes": [
    { "id": "github:org/repoA", "type": "frontend" },
    { "id": "github:org/repoB", "type": "backend" }
  ],
  "edges": [
    { "from": "github:org/repoA", "to": "github:org/repoB", "type": "REST", "endpoint": "/api/users", "method": "GET", "evidence": [{"file": "src/api/users.ts", "line": 14}] },
    { "from": "github:org/repoA", "to": "github:org/repoB", "type": "REST", "endpoint": "/api/orders", "method": "POST", "evidence": [{"file": "src/api/orders.ts", "line": 33}] }
  ],
  "shared_models": [
    { "name": "User", "repos": ["org/repoA", "org/repoB"], "evidence": [{"file": "backend/models/user.py"}] }
  ]
}

- `interactions.mmd`
sequenceDiagram
  participant FE as repoA (Frontend)
  participant BE as repoB (Backend)
  FE->>BE: GET /api/users
  BE-->>FE: 200 application/json [User[]]
  FE->>BE: POST /api/orders { items, userId }
  BE-->>FE: 201 application/json { orderId, status }

- `architecture_system.md` (excerpt)
# System Architecture (2 repos)

Repos:
- github:org/repoA (frontend)
- github:org/repoB (backend)

Integration points:
- repoA → repoB: GET /api/users, POST /api/orders

See interactions diagram in interactions.mmd and per-repo docs for details.

---

---

## 11) Migration & Backward Compatibility
- No changes to `deepwiki_cache_*` format (per-repo cache remains intact).
- New system docs stored under `~/.adalflow/systemdocs/system_<systemId>/` (additive, opt-in flow). [Done]

## 12) Acceptance Criteria
- All criteria listed remain valid; minimal working system implemented with placeholders where detection is not yet enriched. [Partially Done]

## 13) Implementation Notes
- Non-streaming artifact writes; deterministic `systemId`; explicit directories created. [Done]

## 14) Transport Types (FE ↔ BE Alignment)
- FE proxy types defined in `src/app/api/analyze/multi/route.ts`.
- Arrays and enums aligned; added plan for generated enums. [Done]

## 15) Error Handling Plan (Partial Failures)
- Backend accumulates errors; returns 400 all-fail with `systemId`.
- FE surfaces warning on partial success; system page shows error banner. [Done]

## 16) Performance Logging
- Per-repo and total system timings added via `time.monotonic()` logs in `analyze_multiple_repos`. [Done]

## 17) Additional Tests for Errors & Performance
- Added `test/test_api_multi_analyze.py`: validates 400 for empty repos, 200 for happy path, checks artifact files and preview. [Done]

## 18) Decisions & Clarifications
- Always include `systemId` in 400; constrain `repo_type` to enum; local owner `local` with `basename(localPath)`. [Done]

## 19) Enum Sync Strategy (Single Source of Truth)
- Added `shared/constants/repoTypes.json` + generators:
  - FE: `scripts/generate-fe-types.mjs` → `src/types/generated/repoTypes.ts`
  - BE: `scripts/generate-be-types.py` → `api/generated/repo_types.py` [Done]

## 20) CI & Build Decisions
- `package.json` scripts: `gen:types`, conditional `postinstall` for dev only. [Done]
- Deterministic `systemId` rules enforced in code. [Done]

## 21) Hard Determinism & Single-Source Enforcement
- Reference implementation added; JSON-only edits enforced by policy and generators. [Done]
