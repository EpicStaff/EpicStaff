# E2E coverage matrix (DRAFT)

Drafted 2026-11-27 from the code on `developer` @ 1dda3c52a — frontend routes, Django API resources, the project wiki —
and checked against the 65 tests in `tests/e2e/`. **Behaviours are inferred from code, not from a spec:
a row may describe what the code does rather than what the product should do. Correct rows, don't trust them.**

## Legend

| Column | Values |
|---|---|
| **Now** | ✅ covered by API e2e (test file named) · ◐ partly (only setup/one path) · — not covered |
| **Target** | **API** = API e2e (pytest, httpx) · **UI** = Playwright journey · **API+UI** = both · **Manual** = keep manual, reason given · **Unit** = belongs in unit/integration tests, not e2e |
| **P** | **P1** = breaks runs, data or tenant isolation; automate first · **P2** = core feature, automate next · **P3** = nice to have |

Totals in this draft: 111 rows · ✅ 28 · ◐ 24 · — 59 · P1 41 · P2 41 · P3 27.

---

## 1. Auth, organizations, RBAC

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 1.1 | First-setup creates superadmin + org, then closes (409) | ✅ test_auth_rbac | API | P1 | |
| 1.2 | Login → access token; refresh via HttpOnly cookie | ◐ test_auth_rbac, test_ui_login (login page) | API+UI | P1 | Refresh / expiry / logout not tested |
| 1.3 | Password change revokes existing sessions/tokens | — | API | P1 | JWT bound to password hash |
| 1.4 | Sign-up, forgot / reset password (mail) | — | API+UI | P2 | Needs `mailpit` profile in e2e stack |
| 1.5 | Onboarding / unassigned user (no org) | — | UI | P2 | `/onboarding`, `/unassigned` |
| 1.6 | Org switching (JWT + `X-Organization-Id`) | ✅ test_rbac_negative, test_ui_login | API+UI | P1 | UI: account menu switch, flow list follows the org |
| 1.7 | Cross-org access → 404 (graphs, sessions, run, secrets) | ✅ test_rbac_negative, test_sse | API | P1 | Extend to every new tenant resource |
| 1.8 | Custom role permissions enforced (viewer can't create) | ◐ test_rbac_negative (graphs only) | API | P1 | Parametrize over resources × actions |
| 1.9 | `flows:use` gates running and trigger-node writes | — | API | P1 | |
| 1.10 | Secrets USE checked on write (400) | ◐ test_rbac_negative (cross-org only) | API | P1 | Same-org without `secrets:use` untested |
| 1.11 | API keys: create, validate, act in own org, refused on JWT-only/admin | ✅ test_auth_rbac, test_rbac_negative | API | P1 | |
| 1.12 | Personal API keys scoped to one org: a key acts only in its org, an org's admin lists only its keys | ◐ test_rbac_negative | API | P1 | Intended: feature + docs, ~10 django_app API test files. e2e gap: key of org A refused on org B's admin list |
| 1.13 | Workspace admin: organizations, users, roles CRUD | ◐ test_ui_workspace (superadmin: deactivate/reactivate a user; create/edit/delete a role; create/deactivate/delete an org) | API+UI | P2 | Create User dialog, memberships as an org admin not tested |
| 1.14 | Hard delete of user / org | ◐ test_ui_workspace (org, typed confirmation) | API+UI | P2 | User hard delete not tested |
| 1.15 | Profile page, own API keys UI | — | UI | P3 | `/profile/*` |

## 2. Models, providers, secrets

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 2.1 | Quickstart creates secret-backed LLM + embedding bundle | ✅ test_llm_config, test_ui_settings | API+UI | P1 | UI: activate with a key, make it the default; the org's default LLM changes |
| 2.2 | Model catalog: providers, built-in models, custom model rows | ◐ test_llm_config | API | P2 | |
| 2.3 | LLM config: `parameters` validated against catalog, `connection` fields, 400 on removed flat fields | ◐ test_llm_config | API | P1 | The e2e fixture once kept the old flat fields and broke silently |
| 2.4 | `needs_review` / `review_reasons` after catalog drift; a run of a config whose settings the model rejects is refused | — | API | P1 | Intended: model-catalog feature, django_app API tests + AI models page. Run refusal makes it P1 |
| 2.5 | Embedding configs | ◐ (quickstart only) | API | P2 | |
| 2.6 | Extra headers, token prices per config | — | API | P3 | |
| 2.7 | Secrets CRUD; value never returned | ◐ test_ui_settings (add, delete; value never on the page) | API+UI | P1 | API: value never in a response — not asserted yet |
| 2.8 | AI models settings page | ◐ test_ui_settings (add, rename, delete an LLM config) | UI | P2 | Embedding/voice configs, parameters not tested |
| 2.9 | Default models | — | API | P3 | `/api/default-models` |

## 3. Agents, tools, surfaces

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 3.1 | Agent definition CRUD on an LLM config | ✅ test_agent, test_ui_agents | API+UI | P1 | UI: create, pick LLM, edit, reload; tour not tested |
| 3.2 | Surface exposes a collection (RAG tool) | ✅ test_agent | API | P1 | |
| 3.3 | Surface with python tool → agent calls it → sandbox runs it | — | API | P1 | Mock LLM only calls `search_*` tools: extend mock |
| 3.4 | Custom python tools CRUD + configs | ◐ test_ui_tools (create, delete) | API+UI | P2 | Edit, configs, code changes not tested |
| 3.5 | MCP tools: add server, describe (sanitized), agent call | — | API | P2 | Needs a stub MCP server in e2e stack |
| 3.6 | Tool / agent labels, filter presets | — | API | P3 | |
| 3.7 | Copy agent (re-link vs clone, `#N` names) | ◐ test_ui_agents (duplicate from the tree) | API | P2 | Re-link vs clone not checked |
| 3.8 | Staff page | — | UI | P3 | `/staff` |

## 4. Flows — editor and persistence

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 4.1 | Create flow, bulk save nodes + edges | ✅ test_flow_python, test_flow_agent_rag | API | P1 | |
| 4.2 | `save_version` lock: concurrent save → conflict, reload | — | API | P1 | Data loss path |
| 4.3 | Node numbers issued by server (`node_number_seq`) | ◐ (runtime names) | API | P2 | |
| 4.4 | Flow list: create, rename, delete; my / templates, labels, filter presets | ◐ test_ui_flows (create, rename, delete) | UI | P2 | Tabs, labels, filters not tested |
| 4.5 | Open flow in editor, add node from menu, connect ports, save, reload shows same graph | ✅ test_ui_flows, test_ui_flow_editor | UI | P1 | Add a Python node from the right-click menu, drag both connections, save, reload |
| 4.6 | Port rules refuse invalid connections | — | UI | P2 | |
| 4.7 | Undo / redo, keyboard shortcuts | — | UI | P3 | |
| 4.8 | Extract to subgraph / unpack | — | UI | P2 | |
| 4.9 | Notes / note zones, preview mode read-only | — | UI | P3 | |
| 4.10 | Read-only editor without `flows:update`; trigger-node gate | ◐ test_ui_flows (Viewer: no Save, no Run) | UI | P2 | Trigger-node gate not tested |
| 4.11 | Flow versions | — | API | P2 | `/api/graph-versions` |
| 4.12 | Copy flow | — | API | P2 | |
| 4.13 | Flow assistant | — | Manual | P3 | LLM-driven, needs real model |
| 4.14 | Canvas routing / auto-arrange / visuals | — | Manual | P3 | Visual; screenshot diff later if ever |

## 5. Flow execution — node types

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 5.1 | Start → Python → End: run, final state, messages | ✅ test_flow_python | API | P1 | |
| 5.2 | Knowledge node retrieval | ✅ test_flow_agent_rag | API | P1 | |
| 5.3 | Task node with agent + RAG tool | ✅ test_flow_agent_rag | API | P1 | |
| 5.4 | Decision table node (branching) | — | API | P1 | |
| 5.5 | Classification decision table | — | API | P2 | LLM-driven: mock needs structured output |
| 5.6 | Key-value node + key-value tables | — | API | P2 | |
| 5.7 | File extractor node | — | API | P2 | |
| 5.8 | Audio transcription node | — | API | P3 | Mock needs transcription endpoint |
| 5.9 | Subgraph node (child session) | — | API | P1 | |
| 5.10 | Plugin node (`es_plugins`) | — | Manual→API | P3 | Needs signed plugin fixture |
| 5.11 | Python node using a custom venv / custom libraries | — | API | P2 | Slow cold build (~33 s) |
| 5.12 | Python node reads/writes storage (temp creds) | — | API | P1 | |
| 5.13 | Persistent variables across runs | — | API | P2 | `enable_persistent_variables` |
| 5.14 | Run admission: a deactivated org or a suspended plugin's run → 409 before any session is written; triggers only log the refusal | — | API | P2 | Intended: pluggable checks (`run_admission.py`), django_app service tests. Not a rate limit |
| 5.15 | Session timeout (`time_to_live`) ends run | — | API | P2 | manager TTL sweep |
| 5.16 | Stop a running session | — | API+UI | P1 | |
| 5.17 | Error in a node → `error` status, sanitized message | — | API | P1 | |
| 5.18 | Parallel runs | ✅ test_concurrency | API | P2 | Venv race known issue not exercised |
| 5.19 | Run flow from editor, watch live progress | ✅ test_ui_flows | UI | P1 | Sessions panel shows the run to its last message; the session ends on the server |

## 6. Sessions, SSE, history

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 6.1 | SSE ticket: short-lived, one use, required | ✅ test_sse | API | P1 | |
| 6.2 | Live delivery in run order, replay after end | ✅ test_sse | API | P1 | |
| 6.3 | Session list / filter / delete | ◐ test_ui_sessions (list, status, delete) | API+UI | P2 | Filters not tested |
| 6.4 | Session page (`graph/:id/session/:id`) renders messages | ✅ test_ui_sessions | UI | P1 | Opened from the list: status and the Python step's message |
| 6.5 | Sessions follow their flow into the recycle bin: hidden (404) while binned, back on restore, deleted on purge | — | API | P2 | Intended: `test_sessions_follow_binned_flow.py` pins it |
| 6.6 | Session export / import | — | API | P3 | |
| 6.7 | Nightly retention purge | — | Unit | — | Time-based; not e2e |

## 7. Knowledge and storage

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 7.1 | Collection, upload, naive RAG, character chunker, indexing, chunks | ✅ test_rag | API | P1 | |
| 7.2 | Other chunkers + chunk preview, param validation | — | API | P2 | |
| 7.3 | Indexing estimate (tokens/cost) and actual usage | — | API | P2 | |
| 7.4 | Import from storage into a collection | — | API+UI | P2 | |
| 7.5 | GraphRAG | ✅ test_graph_rag (index through mock-llm, basic search from a flow) | API | P2 | Local, global and DRIFT search and the graph views in the UI not tested. Docker images use an AVX2-free LanceDB build, so no AVX2 is needed |
| 7.6 | Knowledge sources UI: create, upload, index, status polling | ✅ test_ui_knowledge | UI | P1 | Whole create dialog (naive RAG, quickstart embedder); the server holds the uploaded text in its chunks |
| 7.7 | Storage: streamed upload, list, info, download | ✅ test_storage, test_ui_storage | API+UI | P1 | UI: upload through the dialog, download matches byte for byte |
| 7.8 | Storage: folders, move/rename, delete → storage bin, restore | ◐ test_ui_storage (folder on upload, rename, delete, restore) | API+UI | P2 | Move (drag and drop) not tested |
| 7.9 | Per-org quota enforced | — | API | P1 | |
| 7.10 | Download needs `files:export`; path safety (`//`, `..`) | — | API | P1 | Security; a `//` path bypass was fixed before |
| 7.11 | Transfer jobs | — | API | P3 | |

## 8. Triggers and integrations

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 8.1 | Webhook trigger: config, POST → run starts | ✅ test_webhook_trigger | API | P1 | Through nginx and the webhook service (direct provider); the run receives the payload |
| 8.2 | Webhook fail-closed 401/404/409, 503 when Django down | ◐ test_webhook_trigger (401 wrong/missing key, 404 unknown path) | API | P2 | 409 and 503 not tested |
| 8.3 | Schedule trigger fires | ✅ test_schedule_trigger | API | P2 | Fires at its start time; switches itself off after its last run. UI cannot set seconds, so API only |
| 8.4 | Telegram trigger | ◐ test_telegram_trigger (test run: an update's selected fields reach the flow; a missing field is empty; an unselected field is refused) | Manual | P3 | An update posted by Telegram is not tested: see Findings |
| 8.5 | Editor test run of a trigger (`test_payload`) | ✅ test_ui_webhooks | API+UI | P2 | "Run with test payload" on the webhook node; the run is a test run |
| 8.6 | Webhook triggers settings page | ◐ test_ui_webhooks (trigger listed with its live URL) | UI | P3 | Create/edit from the page not tested |

## 9. Chat and voice

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 9.1 | Chat bindings / desks CRUD | ◐ test_chat (a desk is created; opt-in: `run_e2e.py --with-chat`) | API+UI | P2 | Edit, delete and the Conversations UI not tested |
| 9.2 | Visitor public API: message → flow run → reply; stop | ✅ test_chat (opt-in: `--with-chat`) | API | P2 | Reply comes from the desk's flow; a foreign Origin is refused; an ended conversation takes no messages; the operator lists it |
| 9.3 | Operator inbox SSE | — | API | P3 | |
| 9.4 | EpicChat widget embed | — | Manual | P3 | CDN widget |
| 9.5 | Realtime voice (`/chats`), Twilio | — | Manual | P3 | External providers, audio |
| 9.6 | Realtime configs CRUD | — | API | P3 | |

## 10. Import / export, recycle bin, audit, plugins, misc

| # | Behaviour | Now | Target | P | Notes |
|---|---|---|---|---|---|
| 10.1 | Export flow → import into another org: ids remapped, runs | ✅ test_import_export, test_ui_import_export | API+UI | P1 | Export is a job (zip with export.json); the imported flow runs in the other org |
| 10.2 | Export excludes dependencies without permission (`X-Export-Excluded`) | — | API | P1 | |
| 10.3 | Re-import reuses existing entities | ◐ test_import_export, test_ui_import_export (flows are never reused: a second import is "<name> #2") | API | P2 | Reuse of dependencies (tools, configs, venvs) not tested |
| 10.4 | Partial (copy-paste) node bundles | — | UI | P2 | |
| 10.5 | Tools / audit presets export-import | — | API | P3 | |
| 10.6 | Delete → recycle bin → restore (with renaming) | ✅ test_ui_recycle_bin, test_ui_storage | API+UI | P1 | Flow, agent, file restore; a flow restored under a taken name becomes "X #2" |
| 10.7 | Purge: superadmin only, API keys refused | ◐ test_ui_recycle_bin (no purge button for a non-superadmin) | API | P2 | Purge itself and API-key refusal not tested |
| 10.8 | Audit trail: run → events searchable, export | ✅ test_audit_trail (opt-in: `run_e2e.py --with-audit`) | API | P2 | Skipped on a normal run; the audit page in the UI not tested |
| 10.9 | Audit presets own/shared, `audit:read/export` | — | API | P3 | |
| 10.10 | Plugins: install, grant, Apps sidebar, gateway check | — | Manual→API | P3 | Needs signed plugin fixture |
| 10.11 | Plugin activity page | — | UI | P3 | |
| 10.12 | Virtual environments page (`/venvs`) | — | API+UI | P3 | |
| 10.13 | Guided tours auto-start once, replay from Help | — | UI | P3 | |
| 10.14 | About dialog / system info endpoint | — | API | P3 | |
| 10.15 | Graph visualization / entity tables | — | UI | P3 | |
| 10.16 | Swagger docs grouping | — | Unit | — | Schema test, not e2e |

---

## What this draft says

- **Covered well:** the core run path (Python, Knowledge, Task/agent), SSE, cross-org 404s, storage upload/download, RAG naive indexing.
- **P1 gaps (20 uncovered P1 rows, plus partly covered ones), API first — the biggest:** save conflict (4.2), decision table and subgraph runs (5.4, 5.9), storage from python (5.12), stop and error paths (5.16, 5.17), `flows:use` (1.9), quota and path safety (7.9, 7.10), webhook trigger (8.1), export/import across orgs (10.1, 10.2), recycle bin restore (10.6), refused runs of configs the model rejects (2.4).
- **First Playwright journeys:** 4.5 (build + save + reload a flow), 5.19 / 6.4 (run and watch it), 7.6 (knowledge source end to end), 1.2 (login + org switch).
- **Harness work these rows need:** mock LLM must learn non-`search_*` tool calls (3.3), structured output (5.5) and transcription (5.8); e2e stack needs the `mailpit` profile for 1.4 (`chat` and `auditor` are opt-in now: `--with-chat`, `--with-audit`); a stub MCP server (3.5); a signed test plugin (5.10, 10.10).

## Findings from the UI journeys

Phase 1 additions: on /flows the Import button shows a download icon and Export an upload icon (swapped); the e2e stack had the audit trail flags on (dev defaults) without the auditor running, so crew sent events nowhere — now off in `tests/e2e/e2e.env`, on with `--with-audit`.

Phase 2 additions: the same for chat — `CHAT_ENABLED` was on (dev default) with no chat service running, so the app offered Conversations and nginx answered `/chat/` with 502; now off in `tests/e2e/e2e.env`, on with `--with-chat`.
Telegram cannot be tested end to end offline: a Telegram trigger needs a public https address (ngrok, or a direct trigger with a public `WEBHOOK_PUBLIC_BASE_URL`), and the bot is registered at a fixed `https://api.telegram.org` with no setting to point it at a mock. The e2e covers the test-run path only.

Defects the browser journeys ran into. Fixed ones are in this branch; the rest need their own tickets.

| Finding | State |
|---|---|
| `app-custom-input` labels were tied to no input (`for=""`, 97 usages): screen readers and `get_by_label` could not find fields | Fixed: unique default id |
| Create-collection dialog: "Embedder" label pointed at a missing id; its name/description ids clashed with the collection page behind the dialog; GraphRAG "LLM Model" label moved focus to that page | Fixed |
| Tools page: a custom tool created while the list is still loading disappears from the list until a reload (the load replaces the list with its earlier snapshot; confirmed in a network trace) | **Open** — `tools-list.component.ts` `loadTools` replaces `allTools`; merge, or gate "Create Tool" on load |
| Auth: navigating while a page's startup token refresh is in flight logs the user out (the aborted refresh already rotated the single-use token server-side; the browser never got the new cookie; next refresh → 401). Seen in a trace: `POST /api/auth/refresh/` ERR_ABORTED, then 401 | **Open** — e.g. a short reuse grace for the previous refresh token, or one shared in-flight refresh |
| Workspace admin dialogs: Create User's per-organization role pickers and its "Role for selected" picker have no accessible name; the Create Role "Organization" picker has none; the "Organization", "Role Name" and "Organization Name" labels have no `for` (the inputs are reached through `aria-label`). Admin tables have no row roles, so rows are found by searching down to one | **Open**, low — same root as the `app-tooltip` finding for the pickers |
| Storage (RustFS) restarted with no error logged while ten flow runs started at once; 7 run starts got 500 `temporary_credential_issue_error` (Django: connection refused to storage:9000). Its peak memory sits at its 256 MiB cap even under light load | **Suspected** out-of-memory kill under the per-service caps — confirm with `docker inspect` (`OOMKilled`) on a repro of `test_concurrency.py` |
| GraphRAG knowledge node saved through the API with `search_configs.graph.search_method` but no per-method settings (`basic`, `local`, ...) runs with no search settings at all, and crew fails with a bare `KeyError: 'search_params'` (`knowledge_search_service.py` `RagSearchConfigFactory.build`) instead of using basic defaults or a clear error | **Open**, minor — the UI may always send the settings; default to basic in `build_rag_search_config`, or refuse the save |
| Quickstart page: "Update default models" is offered for the previous bundle while a new activation is still in flight; `POST /api/quickstart/apply/` takes no body and applies the last bundle the server knows, so confirming early makes the older bundle the default (seen in a trace) | **Open**, minor — disable the action until the activation answers, or send the bundle name |
| Agent page: text typed into "About this Agent" right after picking an LLM was not saved once (the LLM save's answer may refresh the form) | **Suspected**, seen once — needs its own check |
| `django_app` sits at its 1.5 GB memory cap during an e2e run (`docker stats`) | Not a defect: 1.5 GB is its documented budget for one worker (512 MiB × workers + 1 GiB), and the figure includes file cache |
| Shared `app-tooltip` (`shared/components/tooltip/tooltip.component.html`) renders the visible label of every `app-select`, `app-textarea` and slider as a `<label>` with no `for`: across the app those controls have no accessible label (only callers passing `ariaLabelledby` are fine) | **Open**, app-wide — one shared fix: give `app-tooltip`'s label an id and have the controls pass it as `aria-labelledby` |
| Unlabelled controls: agent "LLM Configuration", "Fallback LLM", "Instructions"; tool dialog "Venv" and "Description" | Open, low — tests reach them by placeholder/visible text |

## Status of this matrix

- Every area is tested manually before each release, by whoever takes it that time; there are no written test cases. So **Now = — means "no automated e2e test", not "untested"**.
- This matrix is the first written list of what the product does. Rows checked for intent (feature commit, docs or a django_app test pins the behaviour): 1.12, 2.4, 5.14, 6.5, all intended. Every other row is inferred from code. Area owners: correct your section, add what's missing.
- What manual release testing can't give and automation should: the same depth every release whoever tests, journeys that cross areas (one person per area never runs them end to end), and a record of what was checked.
