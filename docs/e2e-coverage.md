# E2E coverage

What the end-to-end suite in `tests/e2e/` covers, by behaviour.

✅ covered · ◐ partly covered (the cell says which part) · — not covered

111 behaviours: ✅ 95 · ◐ 10 · — 6.

## 1. Auth, organizations, RBAC

| # | Behaviour | Covered by |
|---|---|---|
| 1.1 | First-setup creates superadmin + org, then closes (409) | ✅ test_auth_rbac |
| 1.2 | Login → access token; refresh via HttpOnly cookie | ✅ test_auth_sessions, test_auth_rbac, test_ui_login |
| 1.3 | Password change revokes existing sessions/tokens | ✅ test_auth_sessions, test_auth_mail (reset by email) |
| 1.4 | Sign-up, forgot / reset password (mail) | ✅ test_auth_mail (opt-in: `--with-mail`; no public sign-up exists: accounts come from first-setup or an admin) |
| 1.5 | Onboarding / unassigned user (no org) | ✅ test_auth_sessions, test_ui_onboarding (unassigned page) |
| 1.6 | Org switching (JWT + `X-Organization-Id`) | ✅ test_rbac_negative, test_ui_login |
| 1.7 | Cross-org access → 404 (graphs, sessions, run, secrets) | ✅ test_rbac_negative, test_sse |
| 1.8 | Custom role permissions enforced (viewer can't create) | ✅ test_rbac_matrix (agents, tools, knowledge sources, files, LLM configs, secrets, flows, surfaces, key-value tables) |
| 1.9 | `flows:use` gates running and trigger-node writes | ✅ test_rbac_matrix |
| 1.10 | Secrets USE checked on write (400) | ✅ test_rbac_matrix, test_rbac_negative |
| 1.11 | API keys: create, validate, act in own org, refused on JWT-only/admin | ✅ test_auth_rbac, test_rbac_negative |
| 1.12 | Personal API keys scoped to one org: a key acts only in its org, an org's admin lists only its keys | ✅ test_rbac_matrix, test_rbac_negative |
| 1.13 | Workspace admin: organizations, users, roles CRUD | ✅ test_ui_workspace (users: create, change role, deactivate, delete; roles; organizations) |
| 1.14 | Hard delete of user / org | ✅ test_ui_workspace (user and organization, typed confirmation) |
| 1.15 | Profile page, own API keys UI | ✅ test_ui_profile (personal API keys: create, use, revoke, delete; display name) |

## 2. Models, providers, secrets

| # | Behaviour | Covered by |
|---|---|---|
| 2.1 | Quickstart creates secret-backed LLM + embedding bundle | ✅ test_llm_config, test_ui_settings |
| 2.2 | Model catalog: providers, built-in models, custom model rows | ✅ test_model_catalog (providers, built-in models, custom LLM and embedding models; other organizations do not see them) |
| 2.3 | LLM config: `parameters` validated against catalog, `connection` fields, 400 on removed flat fields | ✅ test_config_validation (parameters and connection checked against the catalog; removed flat fields refused) |
| 2.4 | `needs_review` / `review_reasons` after catalog drift; a run of a config whose settings the model rejects is refused | ◐ test_config_validation (a config on a deprecated model shows needs_review with the reason; refusing a run after the catalog changed is not tested end to end) |
| 2.5 | Embedding configs | ✅ test_embedding_config (create, update, delete, catalog checks; a naive RAG indexes through its own embedding config) |
| 2.6 | Extra headers, token prices per config | ✅ test_llm_run_settings (extra headers reach the LLM; session cost = tokens × the config's prices) |
| 2.7 | Secrets CRUD; value never returned | ✅ test_secrets_api, test_ui_settings (value never in a response; value changed in place, the next run uses it) |
| 2.8 | AI models settings page | ✅ test_ui_settings, test_ui_ai_models (LLM, embedding and voice configs: create, rename, delete; an LLM setting changed in the dialog) |
| 2.9 | Default models | ◐ test_default_models (read, set, clear, cross-org refused, Viewer cannot change; no flow node uses them at run time) |

## 3. Agents, tools, surfaces

| # | Behaviour | Covered by |
|---|---|---|
| 3.1 | Agent definition CRUD on an LLM config | ✅ test_agent, test_ui_agents |
| 3.2 | Surface exposes a collection (RAG tool) | ✅ test_agent |
| 3.3 | Surface with python tool → agent calls it → sandbox runs it | ✅ test_python_tools (agent calls the tool through a surface connection; the sandbox's result reaches the answer) |
| 3.4 | Custom python tools CRUD + configs | ✅ test_python_tool_crud, test_python_tools, test_ui_tools (create, edit code, settings and secrets per connection, delete) |
| 3.5 | MCP tools: add server, describe (sanitized), agent call | ✅ test_mcp_tools (stub MCP server; the description reaches the model cleaned; agent call; auth secret) — there is no describe endpoint; the SSE transport is not tested |
| 3.6 | Tool / agent / surface labels, flow filter presets | ✅ test_labels, test_ui_labels, test_ui_agents (four label trees, flow filter presets; in the browser tool and agent labels, not surface labels) |
| 3.7 | Copy agent (re-link vs clone, `#N` names) | ✅ test_agent_copy, test_ui_agents (re-linked vs cloned, `#2`/`#3` names) |
| 3.8 | Staff page | ✅ test_ui_staff (there is no Staff page: `/staff` opens the Agents page) |

## 4. Flows — editor and persistence

| # | Behaviour | Covered by |
|---|---|---|
| 4.1 | Create flow, bulk save nodes + edges | ✅ test_flow_python, test_flow_agent_rag |
| 4.2 | `save_version` lock: concurrent save → conflict, reload | ✅ test_flow_save_conflict |
| 4.3 | Node numbers issued by server (`node_number_seq`) | ✅ test_flow_node_numbers |
| 4.4 | Flow list: create, rename, delete; my / templates, labels, filter presets | ✅ test_ui_flows, test_ui_flow_list (create, rename, delete; My flows and Templates tabs; labels; filter presets) |
| 4.5 | Open flow in editor, add node from menu, connect ports, save, reload shows same graph | ✅ test_ui_flows, test_ui_flow_editor |
| 4.6 | Port rules refuse invalid connections | ✅ test_ui_flow_editor_actions (a node to itself, input to input, Start to End refused) |
| 4.7 | Undo / redo, keyboard shortcuts | ◐ test_ui_flow_editor_actions (undo and redo by keyboard and toolbar; copy, paste and the Delete key not tested) |
| 4.8 | Extract to subgraph / unpack | — (journey written in test_ui_flow_editor_actions but skipped: the Extract button does not appear in the test browser; the server has no endpoint for it) |
| 4.9 | Notes / note zones, preview mode read-only | ✅ test_ui_flow_editor_actions (note saved and reloaded; a version's preview is read-only) |
| 4.10 | Read-only editor without `flows:update`; trigger-node gate | ✅ test_ui_flows, test_ui_flow_editor_actions, test_rbac_matrix (Viewer adds, connects and saves nothing; trigger nodes need `flows:use`) |
| 4.11 | Flow versions | ✅ test_flow_versions, test_flow_versions_bin_rbac, test_ui_flow_versions_bin (recycle bin: restore and purge) |
| 4.12 | Copy flow | ✅ test_flow_copy |
| 4.13 | Flow assistant | ✅ test_flow_assistant (against the mock LLM) |
| 4.14 | Canvas routing / auto-arrange / visuals | ◐ test_ui_flow_editor_actions (auto-arrange separates nodes and saves positions; routing and visuals not tested) |

## 5. Flow execution — node types

| # | Behaviour | Covered by |
|---|---|---|
| 5.1 | Start → Python → End: run, final state, messages | ✅ test_flow_python |
| 5.2 | Knowledge node retrieval | ✅ test_flow_agent_rag |
| 5.3 | Task node with agent + RAG tool | ✅ test_flow_agent_rag |
| 5.4 | Decision table node (branching) | ✅ test_decision_table |
| 5.5 | Classification decision table | ✅ test_classification_table (mock LLM classifies; fallback model when the primary is unreachable) |
| 5.6 | Key-value node + key-value tables | ✅ test_key_value |
| 5.7 | File extractor node | ✅ test_file_extractor (txt, csv, pdf, docx) |
| 5.8 | Audio transcription node | ✅ test_audio_transcription (opt-in: `--with-audio`; about 20 s per run) |
| 5.9 | Subgraph node (child session) | ✅ test_subgraph_node (child output and child session; a failing child ends the parent in error) |
| 5.10 | Plugin node (`es_plugins`) | — |
| 5.11 | Python node using a custom venv / custom libraries | ✅ test_sandbox_runs (needs the sandbox to reach the package index) |
| 5.12 | Python node reads/writes storage (temp creds) | ✅ test_sandbox_runs |
| 5.13 | Persistent variables across runs | ✅ test_persistent_variables |
| 5.14 | Run admission: a deactivated org or a suspended plugin's run → 409 before any session is written; triggers only log the refusal | ◐ test_run_admission (deactivated organization; suspended plugins and trigger refusals not tested) |
| 5.15 | Session timeout (`time_to_live`) ends run | ✅ test_session_control |
| 5.16 | Stop a running session | ✅ test_session_control |
| 5.17 | Error in a node → `error` status, sanitized message | ✅ test_session_control |
| 5.18 | Parallel runs | ✅ test_concurrency |
| 5.19 | Run flow from editor, watch live progress | ✅ test_ui_flows |

## 6. Sessions, SSE, history

| # | Behaviour | Covered by |
|---|---|---|
| 6.1 | SSE ticket: short-lived, one use, required | ✅ test_sse |
| 6.2 | Live delivery in run order, replay after end | ✅ test_sse |
| 6.3 | Session list / filter / delete | ✅ test_session_filters, test_ui_sessions, test_ui_session_filters (filters, delete, bulk delete, status counts per flow) |
| 6.4 | Session page (`graph/:id/session/:id`) renders messages | ✅ test_ui_sessions |
| 6.5 | Sessions follow their flow into the recycle bin: hidden (404) while binned, back on restore, deleted on purge | ✅ test_sessions_recycle_bin |
| 6.6 | Session export / import | ◐ test_session_transfer (export as JSON and CSV; sessions have no import) |
| 6.7 | Nightly retention purge | — (a scheduled job inside the manager container, 03:30; no HTTP endpoint triggers it) |

## 7. Knowledge and storage

| # | Behaviour | Covered by |
|---|---|---|
| 7.1 | Collection, upload, naive RAG, character chunker, indexing, chunks | ✅ test_rag |
| 7.2 | Other chunkers + chunk preview, param validation | ✅ test_chunkers |
| 7.3 | Indexing estimate (tokens/cost) and actual usage | ✅ test_indexing_usage |
| 7.4 | Import from storage into a collection | ✅ test_collection_import |
| 7.5 | GraphRAG | ✅ test_graph_rag, test_graph_rag_search, test_ui_graph_rag (indexing; basic, local and global search; graph tables and visualization; DRIFT search not tested) |
| 7.6 | Knowledge sources UI: create, upload, index, status polling | ✅ test_ui_knowledge |
| 7.7 | Storage: streamed upload, list, info, download | ✅ test_storage, test_ui_storage |
| 7.8 | Storage: folders, move/rename, delete → storage bin, restore | ✅ test_storage_folders, test_ui_storage, test_ui_storage_move (folders, move, rename, copy, delete, restore, drag and drop) |
| 7.9 | Per-org quota enforced | ◐ test_storage_quota (space accounting per organization; the limit is one deployment-wide setting, so the over-quota refusal is not tested) |
| 7.10 | Download needs `files:export`; path safety (`//`, `..`) | ✅ test_storage_security (download needs `files:export`; `preview` serves the bytes with `files:read`; unsafe paths refused) |
| 7.11 | Transfer jobs | ✅ test_transfer_jobs |

## 8. Triggers and integrations

| # | Behaviour | Covered by |
|---|---|---|
| 8.1 | Webhook trigger: config, POST → run starts | ✅ test_webhook_trigger |
| 8.2 | Webhook fail-closed 401/404/409, 503 when Django down | ◐ test_webhook_trigger, test_webhook_fail_closed (401 wrong or missing key, 404 unknown path or offline trigger, 403 sender outside the allowed list; 503 when the webhook configs are not synced needs a service stopped and is not tested; no 409 exists, an ambiguous path answers 503) |
| 8.3 | Schedule trigger fires | ✅ test_schedule_trigger |
| 8.4 | Telegram trigger | ✅ test_telegram_trigger, test_telegram_webhook (test run; an update posted to the trigger's URL with the secret token starts a run, a wrong token or a non-object body is refused) |
| 8.5 | Editor test run of a trigger (`test_payload`) | ✅ test_ui_webhooks |
| 8.6 | Webhook triggers settings page | ✅ test_ui_webhooks (trigger listed with its URL; create, edit the path, switch offline, delete from the page) |

## 9. Chat and voice

| # | Behaviour | Covered by |
|---|---|---|
| 9.1 | Chat bindings / desks CRUD | ✅ test_chat, test_chat_desks, test_ui_conversations (desks: create, update, pause and resume, delete; the Conversations page with take-over; opt-in `--with-chat`) |
| 9.2 | Visitor public API: message → flow run → reply; stop | ✅ test_chat (opt-in: `--with-chat`) |
| 9.3 | Operator inbox SSE | ✅ test_chat_operator_sse (opt-in `--with-chat`) |
| 9.4 | EpicChat widget embed | — (the widget script loads from an external CDN; nothing in the stack serves it) |
| 9.5 | Realtime voice (`/chats`), Twilio | ◐ test_realtime_service, test_twilio_channels (voice socket refusals; a session reaches the configured provider address with the config's key and ends in error; Twilio channels and settings through the API; no audio round trip, ElevenLabs and Gemini sessions, or Twilio calls) |
| 9.6 | Realtime configs CRUD | ✅ test_realtime_configs, test_ui_ai_models (OpenAI, ElevenLabs, Gemini) |

## 10. Import / export, recycle bin, audit, plugins, misc

| # | Behaviour | Covered by |
|---|---|---|
| 10.1 | Export flow → import into another org: ids remapped, runs | ✅ test_import_export, test_ui_import_export |
| 10.2 | Export excludes dependencies without permission (`X-Export-Excluded`) | ✅ test_export_permissions (the exclusions are on the finished job, `result.excluded`; there is no `X-Export-Excluded` header) |
| 10.3 | Re-import reuses existing entities | ✅ test_import_reuse, test_import_export (dependencies reused; the imported item itself is always new) |
| 10.4 | Partial (copy-paste) node bundles | ✅ test_node_bundles |
| 10.5 | Tools / audit presets export-import | ◐ test_tool_transfer, test_audit_presets (tools and audit presets export and import; venv dependencies not tested) |
| 10.6 | Delete → recycle bin → restore (with renaming) | ✅ test_ui_recycle_bin, test_ui_storage |
| 10.7 | Purge: superadmin only, API keys refused | ✅ test_purge, test_sessions_recycle_bin, test_ui_recycle_bin |
| 10.8 | Audit trail: run → events searchable, export | ✅ test_audit_trail (opt-in: `run_e2e.py --with-audit`) |
| 10.9 | Audit presets own/shared, `audit:read/export` | ✅ test_audit_presets (search and export rights with `--with-audit`) |
| 10.10 | Plugins: install, grant, Apps sidebar, gateway check | — (plugins: waiting for a signed test plugin) |
| 10.11 | Plugin activity page | — (plugins: waiting for a signed test plugin) |
| 10.12 | Virtual environments page (`/venvs`) | ✅ test_ui_venvs (a venv without libraries; builds that need the package index not tested) |
| 10.13 | Guided tours auto-start once, replay from Help | ✅ test_ui_guided_tours |
| 10.14 | About dialog / system info endpoint | ✅ test_system_info, test_ui_about |
| 10.15 | Graph visualization / entity tables | ✅ test_ui_graph_rag, test_graph_rag_search |
| 10.16 | Swagger docs grouping | ✅ test_api_docs (no operation is in the catch-all group) |
