# End-to-end tests

Black-box tests that run against a complete EpicStaff stack through nginx (`http://localhost`),
the same way the frontend and API users reach it. They live in `tests/e2e/` and run on the
host; nothing from the suite is shipped in a service image.

---

## Table of Contents

- [What the suite is](#what-the-suite-is)
- [Prerequisites](#prerequisites)
- [Running locally](#running-locally)
- [What each file covers](#what-each-file-covers)
- [Outputs](#outputs)
- [Running part of the suite](#running-part-of-the-suite)
- [Environment variables](#environment-variables)
- [Troubleshooting](#troubleshooting)
- [Known issues](#known-issues)
- [CI](#ci)

---

## What the suite is

- **Real stack.** `src/docker-compose.yaml` plus the override `tests/e2e/docker-compose.e2e.yaml`,
  started under its own compose project (`-p epicstaff-e2e`).
- **Isolated data.** The override turns the five volumes the main file declares as external
  (`crew_pgdata`, `sandbox_venvs`, `media_data`, `opensearch_data`, `storage_data`) into
  project-local `e2e_*` volumes. `down -v` removes them, and an e2e run never touches the dev
  database or stored files.
- **Mock LLM.** The override adds `mock-llm` (`tests/e2e/mock_llm/server.py`, stdlib only, run
  from the pinned `python:3.12.10-slim` image). It answers OpenAI-compatible chat completions
  and embeddings deterministically: an agent with a `search_*` tool calls it once, then answers
  `ANSWER: <tool result>`; a `CALL_TOOL <tool> <arguments>` marker in the message makes it call
  any offered tool (arguments as JSON or `b64:<base64 JSON>`); it also serves a stub MCP server
  at `/mcp`; the Flow Assistant's prompt gets a canned structured reply; GraphRAG's prompts (entity extraction, community report, search
  answer, grounding check) get canned answers that carry the document's token; embeddings are a
  fixed unit vector (1536 long, or the requested `dimensions`). Its call log is readable at
  `http://localhost:18080/__calls`.
- **Black box.** Tests talk HTTP to nginx only. Bootstrap: first-setup creates the superadmin,
  then a custom role, a user, the user's login and an API key of the user's organization.
  From then on every request uses `X-Api-Key`; the key acts in its own organization (an
  `X-Organization-Id` header is ignored for it).
- **One-shot.** First-setup works once per database, so **every run needs a freshly created
  stack** (`down -v`, then `up -d`).

## Prerequisites

| Tool | Notes |
|---|---|
| Docker with Compose v2 | Images are built from this checkout, or pulled with `IMAGE_TAG`. |
| [uv](https://docs.astral.sh/uv/) | Creates the suite's own venv from `tests/e2e/uv.lock`. |
| Python 3.12.10 | uv picks it up or downloads it. |
| bash | On Windows, use Git Bash or WSL for the commands below. |
| Chromium for Playwright | Once per machine: `uv run --project tests/e2e playwright install chromium`. Only the UI journeys need it. |

Memory, measured with `docker stats` during a full UI run: the containers peak at about 3.7 GB,
Docker's VM at about 5.3 GB; with Chromium and Windows a 16 GB machine dropped to 1.4 GB free.
Use 16 GB RAM and close heavy apps for a run. On Windows, WSL keeps file cache it no longer
needs (its VM held ~1.6 GB more than the containers used); `autoMemoryReclaim=gradual` under
`[experimental]` in `%UserProfile%\.wslconfig` (then `wsl --shutdown`) makes it give memory back.
Video is off by default; add `--video=retain-on-failure` to the pytest arguments to record it.

Free ports: 80 (nginx), 18080 (mock-llm), plus the dev stack's published ports. The containers
have fixed names, so stop the dev stack first.

## Running locally

**One command**, from the repository root (any OS; needs Docker, uv and `make`):

```bash
make e2e                                        # whole suite on images tagged `developer`
make e2e-ui                                     # browser journeys only
make e2e ARGS="--image-tag latest"              # another image tag, e.g. a release
make e2e ARGS="--build frontend -- -k flows"    # this branch's frontend, flow tests only
make e2e ARGS="--from-checkout"                 # every image built from this checkout (release/fix branch)
```

**Audit trail (opt-in).** The e2e stack runs without it (OpenSearch is the heaviest service). `make e2e ARGS="--with-audit -- -m audit"` starts OpenSearch and the auditor for that run (OpenSearch at half its default memory; the stack wait grows to 15 min for its first start); tests marked `audit` skip themselves otherwise.

**Chat (opt-in).** `make e2e ARGS="--with-chat -- -m chat"` starts the chat service and its database for that run and turns `CHAT_ENABLED` on; tests marked `chat` skip themselves otherwise. Both flags can be combined.

**Mail (opt-in).** `make e2e ARGS="--with-mail -- -m mail"` starts mailpit (the `dev` profile) and points Django's SMTP settings at it; tests read the emails through mailpit's API on `127.0.0.1:18025`. `e2e.env` turns SMTP off otherwise, and tests marked `mail` skip themselves. `--full` turns on audit, chat, mail and audio together (heavy: on a 16 GB machine prefer separate runs).

**Audio (opt-in).** `make e2e ARGS="--with-audio -- -m audio"` (or just `-- -m audio`) runs the speech-to-text tests: no extra service, the sandbox image carries the Whisper model, but the CPU run is slow (the first can take minutes), so tests marked `audio` skip themselves otherwise. They record where the time goes (crew before the node, the node, a second run) in `timings.json`.

**Full release check.** All tests take four runs, one stack at a time to keep memory down: `make e2e ARGS="--with-audio"` (audio needs no extra service, about a minute more), then `make e2e ARGS="--no-pull --with-chat -- -m chat"`, then `make e2e ARGS="--no-pull --with-audit -- -m audit"`, then `make e2e ARGS="--no-pull --with-mail -- -m mail"`.

`tests/e2e/scripts/run_e2e.py` (what `make e2e` runs) removes any previous e2e stack, pulls
the images, builds the services named with `--build`, starts the stack, waits for it, runs
pytest, saves the container logs to `tests/e2e/.logs/` when a test failed and removes the
stack (`--keep` leaves it running). It creates `src/.env` with dev values when missing and
otherwise only appends missing variables. Pulled images do not contain your branch's
changes: pass `--build <service>` for each service the branch changes.
**The pulled images must match your checkout.** The `developer` images are rebuilt on every
merge, while the stack's compose file and `src/.env` come from your checkout: an older checkout
can lack a setting a newer image requires (the container then fails its health check with
`Not found environment: <NAME>`). Update your branch from `developer` before `make e2e`, or pass
`--image-tag` for the images your checkout was built for.
**Testing a branch that is not on `developer`** (a release branch and its fixes, any commit):
`--from-checkout` builds every EpicStaff image from the checkout instead of pulling, tagged
`e2e-checkout` so the pulled images stay as they were. The first build takes a while; later ones
reuse Docker's cache. Third-party images (Postgres, Redis, nginx, storage) are still pulled.
Exit code: pytest's, or 10 when the stack could not be started.

The same steps by hand, from the repository root:

```bash
python scripts/envtool.py --dev        # writes src/.env (gitignored)
docker network inspect mcp-network >/dev/null 2>&1 || docker network create mcp-network
                                       # declared external in compose

DC="docker compose -p epicstaff-e2e --env-file src/.env --env-file tests/e2e/e2e.env \
  -f src/docker-compose.yaml -f tests/e2e/docker-compose.e2e.yaml"

$DC up -d                              # ~5.5 min on a fresh database (migrations)
uv run --project tests/e2e python tests/e2e/scripts/wait_for_stack.py
uv run --project tests/e2e pytest tests/e2e -v --junitxml=tests/e2e/.timings/junit.xml
$DC down -v --remove-orphans           # fresh database for the next run
```

- The UI journeys drive the frontend image the stack runs. With pulled images
  (`IMAGE_TAG=...`), a frontend change on your branch is not in it: build that one image
  first (`$DC build frontend`), then `up -d --no-build`.

- `tests/e2e/e2e.env` is for the test stack only: never pass it to a real deployment. It
  lengthens the JWT lifetime, keeps first-setup open and turns SSL off.
- `e2e.env` comes **after** `src/.env`, so its values win:
  - the mock LLM's embedding URL;
  - only the `realtime` compose profile (no mailpit) and SMTP off (`DJANGO_EMAIL_HOST=none`);
  - a 2 h access-token lifetime: the suite logs in once per user because login is throttled;
  - first-setup over HTTP;
  - plain HTTP;
  - a public-looking `WEBHOOK_PUBLIC_BASE_URL` (`https://e2e-webhooks.example.com`) so Telegram
    triggers are accepted; only the URL text in `live_url` changes, requests still go to nginx on
    localhost.
- `up -d` returns once Django is healthy; `wait_for_stack.py` then also checks
  first-setup and mock-llm. With `E2E_COMPOSE_CMD="$DC"` it also waits for every container
  to be running and healthy, and stops at once when one crashes (CI sets it).
- A run on a fresh stack takes about 9 minutes for the API tests and about 23 minutes with the
  browser journeys, after the stack is up.

## What each file covers

| File | Covers |
|---|---|
| `test_auth_rbac.py` | Each bootstrap step (status codes and response shape), first-setup closed afterwards (`409 setup_already_completed`), superadmin login. |
| `test_llm_config.py` | Quickstart with the API key, a custom model, an LLM config on it whose `connection` points at mock-llm, bound to the quickstart secret. |
| `test_storage.py` | Streamed raw-body upload through nginx, list, info, byte-exact download. |
| `test_rag.py` | Collection, document upload, naive RAG with the character chunker, indexing via mock embeddings, chunks contain the run's token. |
| `test_chunkers.py` | Chunk preview for each chunker (token with overlap, character and regex, markdown sections, JSON, CSV with the header repeated, HTML sections); a new preview replaces the old one; invalid chunk settings refused with the field named, on update and on preview. |
| `test_indexing_usage.py` | Indexing estimate (shape, grows with content, adds up over documents, unsaved overrides, refusals); after indexing, the recorded usage matches the tokens the mock embedder received, a second run adds to the total; GraphRAG records LLM tokens. |
| `test_collection_import.py` | Import from storage into a collection: a file (same bytes, the storage file stays), a folder (unsupported types skipped), duplicates refused, unknown ids 404; an imported document indexes. |
| `test_graph_rag_search.py` | GraphRAG local search (entities in the prompt, no map step) and global search (map then reduce, the token reaches the answer through the community report); invalid search settings refused at flow save; graph tables, entity detail and visualization through the API. |
| `test_ui_graph_rag.py` | Browser (marker `ui`): a GraphRAG collection's Data Tables tab shows the extracted entities and the report; the Visualization tab counts 2 entities and 1 relationship. |
| `test_storage_folders.py` | Storage folders: create (twice → 409), move (a taken name gets `#N`, into itself refused), rename (children follow), copy, delete to the storage bin and restore (a taken path is renamed `#2`), a folder restored with its files. |
| `test_storage_quota.py` | Storage accounting per organization (`upload-limits`): uploads and copies take space, a move does not, deleted files still count until the bin is purged; organizations are independent. The quota limit itself is one deployment-wide setting, so the over-quota refusal is not tested. |
| `test_storage_security.py` | A role without `files:export` lists and reads info but cannot download or zip (it can read the bytes through `preview`, pinned as current behaviour); unsafe paths (`..`, backslash, null byte, encoded forms, the bin folder, another organization's root) refused on every storage operation; nothing is written outside the organization's root. |
| `test_transfer_jobs.py` | Transfer jobs: an export job runs to completed, list filters, the zip download, a one-time download ticket, other users and organizations get 404, delete and clear. |
| `test_ui_storage_move.py` | Browser (marker `ui`): drag a file and a folder onto another folder in the storage tree; the server has them at the new path. |
| `test_graph_rag.py` | GraphRAG on a new collection, with embedder and LLM configs pointed at mock-llm: indexing completes and the extraction prompt carried the document; a flow's knowledge node (basic search) answers with the document's token. |
| `test_agent.py` | Knowledge surface, agent definition on the mock LLM, the legacy `instructions` field is refused. |
| `test_flow_python.py` | Flow A (Start → Python `a + b` → End): save, run, final state, session messages. |
| `test_flow_agent_rag.py` | Flow B (Start → Knowledge → Task with the RAG tool → End): retrieval, agent answer from the tool, mock-llm received the tool result. |
| `test_sse.py` | Runtime delivery of a flow B run: subscribed while the run is going, the knowledge and task nodes' `finish`, `graph_end` and the `end` status arrive live (after the replay's initial status), node finishes in run order and before the completion events; prompt first event; replay of an ended flow A run; ticket refusals; another org's session. |
| `test_rbac_negative.py` | API keys refused on JWT-only endpoints, a key acts in its own org (no header needed, another org's header ignored), a JWT without an org header or with another org's header is refused, other-org access, Viewer cannot create. |
| `test_concurrency.py` | Ten parallel flow A runs (marker `load`). |
| `test_ui_login.py` | Browser (marker `ui`): log in through the login page as a Viewer of two organizations, see the own org's flow only, switch the organization from the account menu, see the other org's flow only. |
| `test_ui_flows.py` | Browser (marker `ui`): create, rename and delete a flow from the flow list; rename a node in the editor, save, reload and find it stored; run a flow from the editor until its last message and the session ends; a Viewer sees the flow without Save or Run. |
| `test_ui_knowledge.py` | Browser (marker `ui`): build a collection through the whole create dialog (upload, naive RAG on the quickstart embedder, select the document, confirm the estimate), wait for indexing and find the uploaded text in its chunks; delete a collection (gone from the list and the API). |
| `test_ui_agents.py` | Browser (marker `ui`): create an agent, pick its LLM, edit "About", reload and find the stored values (fields save on blur, no Save button); duplicate and delete an agent from the tree; copies are numbered `#2`, `#3` and keep the source's settings; create a label on one agent, tick it on another, filter the list by it, delete it (the agents stay). |
| `test_realtime_configs.py` | Voice provider configs (OpenAI, ElevenLabs, Gemini): create, read, list, update, delete (`llm_configs:delete`); name and field validation, names unique per organization; secret binding needs `secrets:use` (also OpenAI's transcription key and a `base_url` change on a config with a key); unknown or other-organization secrets refused; other organization gets 404; a config used by a hidden agent cannot be deleted (403 `in_use_restricted`, 207 in bulk), one used by a visible agent is deleted and the agent keeps no link. |
| `test_realtime_service.py` | The realtime service through nginx, no audio and no provider: the route is proxied; the voice WebSocket is refused (403 on the upgrade) without a token, with an invalid token or an API key, without or with an unknown connection key, and for a user outside the organization (the key survives); a valid ticket upgrades, the service connects to the config's `base_url` (mock-llm sees `GET /v1/realtime` with the config's key), ends the session and the chat is stamped `error`; the key is single-use; `init-realtime` refusals. A real voice round trip is not covered (needs a mock of OpenAI's realtime WebSocket protocol). |
| `test_twilio_channels.py` | Voice channels and Twilio settings via the API (no call is placed): channel create, point at an agent, disable, delete, other-organization 404; Twilio settings create / read / update / overwrite / delete, required fields, secret scoping, phone number refusals that come before Twilio is asked; `POST /voice/<token>` refusals through nginx (unknown token, no agent, a call without Twilio's signature, disabled channel). The voice address is built from `WEBHOOK_PUBLIC_BASE_URL`. Real calls stay manual: they need Twilio to reach that address with the real auth token. |
| `test_ui_tools.py` | Browser (marker `ui`): in the Tools section of the agents page create a custom Python tool (template code; the pane saves by itself, no Save button), find it by search, delete it; write the code in the editor, reopen the tool, find the stored code and edit it. The code is set through Monaco's own API (`window.monaco`), since typing into its hidden textarea is unreliable. |
| `test_ui_labels.py` | Browser (marker `ui`): in the Tools section of the agents page create a label on an open tool, filter the list down to it, delete it. |
| `test_ui_staff.py` | Browser (marker `ui`): `/staff` opens the Agents page (there is no separate Staff page), which lists the organization's agent; delete it from the tree. |
| `test_python_tools.py` | An agent calls a custom Python tool through a surface connection (mock marker `CALL_TOOL`), the sandbox runs it and its result reaches the answer and the session's tool events; the next run uses edited code; connection settings, including a secret marker, reach the sandbox without the secret appearing in the session or the LLM requests. |
| `test_python_tool_crud.py` | Custom Python tools: create, read, update, delete, bulk delete, validation (names, entrypoint, timeout, description, undeclared secrets); surface connection rules; an update that would break connections needs confirmation (409, then 200); cross-org 404. |
| `test_mcp_tools.py` | MCP tools against a stub MCP server in mock-llm (`POST /mcp`, streamable HTTP): create, update, delete, validation, cross-org 404; an agent calls the remote tool and its result reaches the answer; the server's description reaches the model marked as external, without control characters and cut to 1024 characters; an auth secret is sent as a bearer token. |
| `test_labels.py` | Flow, tool, agent and shared-surface labels (four separate trees): unique names, nesting, no cycles, rename, delete detaches and cascades; a label of another tree is refused; a surface an agent owns takes no labels; flows filtered by a label include its sub-labels; flow filter presets are private to their author; cross-org 404. |
| `test_agent_copy.py` | Copying an agent: names `#2`, `#3`; the LLM config, labels, shared surfaces and tools are re-linked; surfaces the agent owns are cloned with their connections; needs surfaces create when it owns surfaces; cross-org 404. |
| `test_ui_recycle_bin.py` | Browser (marker `ui`): restore a flow and an agent binned through the API; a non-superadmin sees no Delete permanently; a flow restored while its name is taken comes back as "<name> #2". Shared steps: `helpers/ui.py` `open_recycle_bin_row`, `restore_row`. |
| `test_ui_settings.py` | Browser (marker `ui`): activate a quickstart and make it the default (the org's default LLM changes); add an LLM config (OpenAI, catalog model, Base URL to mock-llm), rename it, delete it; add a secret, check its value never reaches the page, delete it. |
| `test_webhook_trigger.py` | A webhook through nginx and the webhook service starts a run that receives the payload; a wrong or missing key gets 401, an unknown path 404. Resources in `fixtures/webhooks.py` (secret of 32+ characters). |
| `test_webhook_fail_closed.py` | An offline trigger's URL answers 404 and starts no run, and serves again once back online; a `list` trigger refuses a sender outside its allowed ranges with 403 before the secret is checked (no run), accepts one inside (the secret is still required), and a changed list takes effect; a range covering every address and an empty list are refused. 409 does not exist and 503 needs a stopped service, so neither is covered. |
| `test_telegram_webhook.py` | A Telegram update posted to the webhook service (trailing slash, `X-Telegram-Bot-Api-Secret-Token`) starts a run whose variables carry `message.text`; the flow saves although registering the fake bot token at Telegram fails; a wrong, missing or wrong-header token gets 401; a body that is not a JSON object or not JSON gets 400, and none of these start a run. |
| `test_ui_webhooks.py` | Browser (marker `ui`): the webhook node shows its URL and "Run with test payload" runs the flow; the trigger is listed in settings with its live URL; from the settings page a trigger is created (direct, path, secret), its path edited, taken offline and deleted, each confirmed on the server. |
| `test_import_export.py` | Export a flow (a job → zip with `export.json`), import it into another organization and run it; importing again creates "<name> #2". |
| `test_export_permissions.py` | An export leaves out agents, tools, collections and subflows the exporter may not export; they are listed on the finished job (`result.excluded`), named only when the exporter can read them; the same rule for a partial (node) export. |
| `test_import_reuse.py` | Importing the same flow twice creates numbered flows but reuses its tool, agent, surface and LLM config; a dependency whose content changed is imported as a numbered copy. |
| `test_node_bundles.py` | Copy-paste of nodes: a partial export of two connected nodes imports with new ids and the same content (unsaved; the flow's next save stores it); a pasted agent task reuses its agent, tool, surface and LLM config. |
| `test_tool_transfer.py` | A custom tool exported and imported into another organization keeps its content; importing it again creates a numbered copy (the imported item itself is never reused); export and import need their rights. |
| `test_purge.py` | Purging binned agents, tools, collections and files: only a superadmin with a login of the item's organization (API keys and members 403, another organization 404); purged items leave the bin and cannot be restored. |
| `test_audit_presets.py` | Audit presets: private until shared, others cannot change a shared one, names unique per author, `audit:read` needed for every action, export and re-import; with `--with-audit` (marker `audit`) the audit token's rights match the role and export needs `audit:export`. |
| `test_ui_venvs.py` | Browser (marker `ui`): the virtual environments page lists a venv made through the API, opens its edit dialog and deletes it. |
| `test_ui_guided_tours.py` | Browser (marker `ui`): Quick Start opens by itself for a user who has not seen it, closing it marks it completed on the server, it does not return after a reload; it can be replayed from Help. |
| `test_system_info.py` | `/api/system-info/`: logged in only, its exact fields and types, not cached. |
| `test_ui_about.py` | Browser (marker `ui`): Help → About shows the version, branch, commit, import version and feature flags the API reports. |
| `test_api_docs.py` | The OpenAPI schema: one tag per operation, every tag declared, the Swagger page loads. No operation is in the catch-all group "Other". Skipped when the docs are not served (DEBUG off). |
| `test_ui_import_export.py` | Browser (marker `ui`): Export from the flow card downloads the zip; Import from the flow list (file picker, optional code review) adds "<name> #2". |
| `test_ui_flow_editor.py` | Browser (marker `ui`): add a Python node from the canvas's right-click menu, drag Start → Python → End, save; the server and the reloaded canvas have both connections. Ports are found by the canvas library's `data-f-output-id` / `data-f-input-id`. |
| `test_ui_flow_list.py` | Browser (marker `ui`): the My flows and Templates tabs; a flow label created in the sidebar, attached in the flow's Edit dialog, filtering the list; a filter preset saved, applied and deleted. |
| `test_ui_flow_editor_actions.py` | Browser (marker `ui`): forbidden connections (a node to itself, input to input, Start straight to End) draw nothing and are not saved; undo and redo by keyboard and toolbar; a note saved, reloaded, and read-only in a version's preview (versions saved from the UI); auto-arrange separates stacked nodes and saves their positions; a Viewer can drag a node on the canvas but adds, connects and saves nothing; trigger nodes are offered only with `flows:use`. Extract to subflow and unpack is written but skipped: in the test browser the selected nodes never bring up the Extract button. |
| `test_flow_save_conflict.py` | A save from an outdated `save_version` is refused (409 `graph_version_conflict`) and stores nothing; reloading and saving again works; of two simultaneous saves from one version exactly one wins; `PATCH` uses the same lock. |
| `test_flow_node_numbers.py` | The server numbers nodes per flow in save order; a sent number is ignored; deleted numbers are not reused; another flow starts at 1. |
| `test_flow_versions.py` | Flow versions: a save makes none; create, list, read, rename, delete; preview returns the snapshot and writes nothing; restore (needs the current `save_version`) brings content, name and wiring back and the flow runs; optional backup before restore; a version becomes a new flow; cross-org 404, read-only members refused. |
| `test_flow_versions_bin_rbac.py` | Binned flow versions through the API: seeing them needs `flows:read`, restoring `flows:create`, and also `flows:use` when a version of a binned flow holds a trigger node; purging is for a superadmin only; another organization's version is not found. |
| `test_ui_flow_versions_bin.py` | Browser (marker `ui`): a deleted flow version is restored from the recycle bin into its flow; a version of a binned flow comes back as a new flow, and versions of one binned flow restored together share one new flow; a binned flow lists its nodes and its versions. |
| `test_flow_copy.py` | Copying a flow: names `#2`, `#3`; nodes and edges cloned with new ids and the same content; labels re-linked; the copy saves on its own and runs to the same result; read-only members refused; cross-org 404. |
| `test_flow_assistant.py` | The Flow Assistant against the mock LLM (which answers its prompt with its structured reply, and follows its tool call): reply streamed and stored, history sent with the next message, the organization's default LLM used and overridden by the assistant's own; no LLM gives an error frame; conversations private to their author; cross-org 404. |
| `test_schedule_trigger.py` | A schedule node fires at its start time and starts a run on its own, then switches itself off after its one run. |
| `test_audit_trail.py` | Marker `audit`, opt-in (`--with-audit`): a run's events are searchable through `/auditor/` with a Django-minted token, and export as JSON; search without a token is refused. Skipped when the stack has no audit trail. |
| `test_telegram_trigger.py` | A Telegram update sent as a test run (`/api/run-session/test/`) reaches the flow: the node copies its selected fields into variables, a field the update lacks is empty, a field not selected is refused. Telegram itself cannot reach the stack (Telegram needs a public https address, and the bot is registered at the fixed api.telegram.org), so a real incoming update is not tested. |
| `test_chat.py` | Marker `chat`, opt-in (`--with-chat`): a desk bound to an echo flow answers a visitor's message through the flow; the operator lists the conversation; a visitor from another Origin is refused; an ended conversation takes no more messages. |
| `test_chat_desks.py` | Marker `chat`, opt-in: desks (bindings) created against the chat contract, read, updated, paused (a paused desk refuses new visitors, 410) and resumed, deleted; a flow that breaks the contract leaves the desk paused; another organization gets 404. |
| `test_chat_operator_sse.py` | Marker `chat`, opt-in: the operator inbox stream (ticket from `/inbox/stream-ticket`) delivers a visitor's message, the flow's reply and the conversation's close; a missing or unknown ticket is refused. |
| `test_ui_conversations.py` | Browser (markers `ui`, `chat`), opt-in: the operator opens a desk's conversation, sees the visitor's message and the flow's reply, takes it over and replies; the visitor receives the operator's reply. |
| `test_ui_workspace.py` | Browser (marker `ui`), as the superadmin (`superadmin_page`): deactivate and reactivate a user made through the API; create a role with Flows: View, add Agents: View, delete it; create an organization, deactivate it, delete it with the typed confirmation; create a user in the admin's organization through the Create User dialog, change its role, delete it permanently. Lists are searched down to one row first. |
| `test_ui_profile.py` | Browser (marker `ui`), as a fresh Viewer: create a personal API key on the profile page, the key works against the API, revoke it and delete it, then the API refuses it; change the display name. |
| `test_ui_onboarding.py` | Browser (marker `ui`): a user with no organization lands on the unassigned page, cannot open workspace pages, and can log out. |
| `test_auth_sessions.py` | Login sets an HttpOnly refresh cookie; refresh rotates it and a replayed token is refused; logout revokes it; a password change revokes every earlier access token, refresh token and API key; a user with no organization gets no org data. |
| `test_rbac_matrix.py` | Custom roles per resource (agents, tools, knowledge sources, files, LLM configs, secrets, flows, surfaces, key-value tables): read-only can list but not create, create can create; `flows:use` gates runs and trigger-node saves; secrets USE gates binding a secret; an org admin sees and deletes only its own org's API keys. |
| `test_auth_mail.py` | Marker `mail`, opt-in (`--with-mail`): forgot password answers alike for known and unknown emails, the emailed link resets the password once and revokes earlier sessions, only the newest link works, a weak password keeps the link usable. Two tests run without the flag: with no mail server the reset request says so (skipped with `--with-mail`), and an unknown reset token is refused. Accounts cannot be created anonymously (no public sign-up). |
| `test_file_extractor.py` | File Extractor node: text, CSV, PDF and DOCX (built with the standard library) read from storage through the flow's Flow files (each file a row with View, saved with the flow and picked by the node); a file not in the Flow files is refused. |
| `test_audio_transcription.py` | Marker `audio`, opt-in (`--with-audio`): Audio to Text node transcribes a 3.8 s clip ("hello world", "sunny"); first and second run timed separately. |
| `test_sandbox_runs.py` | Python node in a custom venv built from an uploaded custom-library wheel (and not in the default venv); Python node reading and writing storage with temporary per-session credentials, a Flow files row with View only refused a write. |
| `test_session_control.py` | A session past its `time_to_live` ends `expired` (manager sweep, 15 s); stop ends a sleeping run as `stop`; a raising node ends `error` with a sanitized session message. |
| `test_decision_table.py` | Decision table node: each condition group routes to its own node, nothing matching takes the default; only the routed branch runs. |
| `test_classification_table.py` | Classification decision table: the mock LLM classifies each ticket (marker `E2E-CLASSIFY`) and the run takes that route; with the prompt's model unreachable, the fallback model answers. |
| `test_key_value.py` | Key-value node writes to a key-value table and a later run reads it; overwrite; a missing key reads as not found. |
| `test_subgraph_node.py` | Subflow node: the parent gets the child's output and a child session is stored with the child's messages; a failing child ends the parent in error, and the parent's session then holds the subflow's start and the Subflow node's error card (`subflow_failed`), with no child session. |
| `test_persistent_variables.py` | A persistent Start variable is stored for the organization and carries a counter across runs (1, 2, 3). |
| `test_run_admission.py` | A run of a deactivated organization's flow is refused (409 `organization_inactive`) before any session is written; after reactivation it runs. |
| `test_model_catalog.py` | Providers and the built-in models from the catalog; built-in model rows cannot be changed; custom LLM and embedding models: create, unique name, rename, delete (refused while a config uses one); another organization does not see them. |
| `test_config_validation.py` | LLM config parameters and connection fields checked against the catalog's schemas (out of range, wrong type, choice not offered, unknown or unsupported parameter, missing required connection field, removed flat fields), extra headers and token price pairs validated; a valid config is stored as sent; a config on a deprecated model shows `needs_review`. |
| `test_embedding_config.py` | Embedding configs: the same catalog checks, create, update, delete, cross-org 404; a naive RAG on its own embedding config indexes through it (the mock saw its model and its extra header). |
| `test_llm_run_settings.py` | An LLM config's extra headers reach the LLM call; the mock's call log never holds credentials; the session's cost equals prompt and completion tokens times the config's prices. |
| `test_secrets_api.py` | Secrets API: the value is never in a response; the value changes in place and the next run sends the new one; size and name limits; cross-org 404. |
| `test_default_models.py` | The organization's default models: read, set, keep omitted fields, clear, refused for a config of another organization, read-only for a Viewer; a deleted default config clears the field. |
| `test_ui_ai_models.py` | Browser (marker `ui`): create, rename and delete an embedding configuration and a voice configuration; an LLM configuration's temperature is kept inside the catalog's range in the dialog and the chosen value is stored. |
| `test_ui_sessions.py` | Browser (marker `ui`): a finished run (made through the API) is listed as Completed in `/sessions` and opens in its run view with its Python step; a run is deleted from the list and gone from the server. |
| `test_ui_session_filters.py` | Browser (marker `ui`): on `/sessions` the Flow name filter leaves only that flow's runs, then the Status filter leaves only the failed one. |
| `test_session_filters.py` | Session list filters (flow id and name, status, trigger type, test runs, id search, date range, limit), newest first; delete one and bulk delete; another organization's sessions untouched; a read-only member refused. Status counts per flow. |
| `test_sessions_recycle_bin.py` | A binned flow's sessions are hidden (404, not listed, not counted, not exportable) and come back on restore; purging the flow (superadmin only) deletes them. |
| `test_session_transfer.py` | Session export as JSON and CSV matches the stored messages (variables and status data are not exported); export by flow; refused for another organization and without the export right. Sessions cannot be imported. |
| `test_ui_storage.py` | Browser (marker `ui`): upload a file into a new folder through the Add files dialog, download it (same bytes), rename it, delete it; restore a deleted file from `/recycle-bin/files`. Tree items are found by their `storage-tree-item` test id and name; their menu opens on a right click. |

Shared resources are session fixtures:
- `conftest.py`: bootstrap chain, warm-up run, clients.
- `fixtures/llm.py`, `fixtures/knowledge.py`, `fixtures/agents.py`, `fixtures/orgs.py`.
- `fixtures/ui.py`: Playwright settings (base URL, viewport, `data-test` as the test id
  attribute), the UI users and an editor-runnable flow. The journeys share one user per role
  (`BrowserLogin`): login is throttled per email, so the first journey logs in on the page and
  the next ones resume from its cookies. Refresh tokens are single-use, so each journey hands
  its own cookies on when it ends. Flows a journey only opens are created
  through the API, laid out on the canvas (`metadata.position`), so no node covers another.
- Editing journeys use their own role, `UI_EDITOR_PERMISSIONS` (the API tests' runner role plus
  tools, and delete on LLM configs and secrets), so the API tests keep their minimal role; API
  cross-checks of tools use the superadmin.
- The quickstart journey changes the org's default models and puts them back afterwards.

Every file therefore runs on its own. Helpers live in `helpers/`:
- `api.py`: client, logging, error envelope.
- `polling.py`, `flows.py`, `sse.py`, `payloads.py`, `mock_llm.py`.
- `redaction.py`, `timings.py`.

## Outputs

- **`tests/e2e/.timings/timings.json`** (gitignored). It merges `stack_ready.json` from
  `wait_for_stack.py` with:
  - `bootstrap_seconds`, `warm_up_seconds`;
  - `flow_python_run_seconds`, `flow_agent_rag_run_seconds`;
  - `rag_indexing_seconds`, `sse_first_event_seconds`;
  - `sse_live_attempts` (runs the live SSE check needed, normally 1);
  - `sse_post_to_initial_status_seconds`, `sse_post_to_end_seconds` (the margin the live SSE
    check has: run-session POST to the replay's initial status, and to the live `end`);
  - `concurrency_wall_seconds`, `concurrency_run_p50_seconds`, `concurrency_run_p95_seconds`.
- **JUnit** with `--junitxml=<path>`. Under `tests/e2e/.timings/` it is gitignored.
- **Diagnostics on failure.**
  - Every request is logged (method, URL, status, duration) and shown with a failing test.
  - An unexpected status shows the response body.
  - A failed run shows the session status, `status_data` and its messages.
  - Bootstrap failures name the step.
- **Secret redaction.** Credentials the suite creates (passwords, JWTs, API keys, SSE
  tickets) are scrubbed from log lines and assertion messages, and the suite's own variables
  holding them print as `<redacted>`. Under `--showlocals`, library frames are not scrubbed:
  httpx / httpcore / h11 request objects can show the raw `X-Api-Key` header or an SSE ticket
  in a URL. Do not share `--showlocals` output from a run against a stack with real data.

## UI journeys (Playwright)

Tests marked `ui` drive Chromium through `pytest-playwright` against the same stack, after the
same bootstrap. Set up data through the API fixtures; spend browser steps only on what the
journey checks.

- **Locators.** Find controls and containers (buttons, inputs, dialogs, menu items, rows) by
  their stable `data-test` id with `get_by_test_id(...)`, never by their wording: a wording-only
  UI change must not break a test. Visible text is for user data (names, emails, URLs) and
  business results (a session status, a finished message). A new UI feature adds `data-test`
  to the controls a journey uses. Never select by CSS class.
- **Test ids on component tags.** When the id sits on a shared component's tag (`app-button`,
  `app-custom-input`, `app-select`, `app-search`), chain `.locator("button")` /
  `.locator("input")` / `.locator("textarea")` to reach the native element. Repeated ids (cards,
  rows, options) are narrowed with `.filter(has_text=<user data>)`.
- **Assertions.** Use `expect(...)`, which waits (up to 15 s, set in `fixtures/ui.py`: late in a full run the lists hold hundreds of test items and load slowly); never `time.sleep` or `wait_for_timeout`.
- **Let a page finish loading before the next `goto`.** Each load refreshes the login token,
  and refresh tokens are single-use: a `goto` that aborts that refresh logs the user out.
  Wait for something the page shows first.
- **Never wait for a toast.** Toasts disappear after a few seconds and a slow step misses
  them. Wait for what stays: the server state through the API (`helpers.polling.poll`), a
  status on the page, a button that becomes enabled. Then check the page.
- **On failure** a trace and a screenshot are kept under
  `tests/e2e/.playwright-results/`. Open a trace with `uv run --project tests/e2e playwright show-trace <trace.zip>`.
  A trace records what was typed and the requests, the test users' passwords and tokens
  included: share traces only from a throwaway stack.
- **Watch a run:** add `--headed --slowmo 300`.
- Only the UI journeys: `-m ui`; everything else: `-m "not ui"`.

## Running part of the suite

```bash
uv run --project tests/e2e pytest tests/e2e/test_rag.py -v      # one file (still needs a fresh stack)
uv run --project tests/e2e pytest tests/e2e -m "not load" -v    # skip the concurrency test
```

Each pytest invocation runs the bootstrap again, so reset the stack between invocations.

## Environment variables

| Variable | Default | Used by |
|---|---|---|
| `E2E_BASE_URL` | `http://localhost` | suite, `wait_for_stack.py` |
| `E2E_MOCK_LLM_URL` | `http://localhost:18080` | suite, `wait_for_stack.py` |
| `E2E_STACK_TIMEOUT` | `600` (seconds) | `wait_for_stack.py` |
| `E2E_TIMINGS_DIR` | `tests/e2e/.timings` | suite, `wait_for_stack.py` |

## Troubleshooting

- **`bootstrap step 1 (readiness): ... DB is not fresh`**: first-setup was already used. Run
  `$DC down -v --remove-orphans` and `$DC up -d`. If the message says first-setup over HTTP is
  closed, `DJANGO_FIRST_SETUP_MODE` is not `open`; check that `e2e.env` is passed second.
- **Every python run ends in `error` on Linux.** Kernels before 6.12 (Landlock ABI below 6)
  cannot provide the sandbox's signal isolation, and the sandbox refuses to run code. Add
  `SANDBOX_REQUIRE_SIGNAL_ISOLATION=false` to `tests/e2e/e2e.env` locally (never with real
  data).
- **Container name already in use.** All containers have fixed names: stop the dev stack
  before `up`.
- **Port 18080 in use.** mock-llm publishes `127.0.0.1:18080:8080`; free the port, or
  change the mapping in the override and set `E2E_MOCK_LLM_URL`.

## Known issues

- **The old sandbox service had a parallel venv creation race; not yet re-checked on
  `sandbox_new`.** The old service built one venv per library set with no lock per venv path.
  When parallel runs needed a venv that did not exist yet, they all built it in the same
  directory at once and corrupted each other's pip install; while that happened the API could
  also stop answering for more than 30 s. `sandbox_new` builds each venv once, in a staging
  directory, and holds the jobs that need it until the build finishes. In a full run the
  concurrency batch runs last on an already-built venv, so it does **not** exercise this. To
  check it, run the batch alone on a fresh stack (`$DC down -v --remove-orphans`, `$DC up -d`,
  `wait_for_stack.py`), then `uv run --project tests/e2e pytest tests/e2e/test_concurrency.py -v`.
- **The live SSE check may start up to three runs.** Subscribing needs the session id that
  the run-session POST returns, so the run's earliest asserted event (the knowledge node's
  `finish`) can precede the subscription: with the mock LLM the knowledge node can finish
  within ~30 ms. The live runs therefore make mock-llm hold every embeddings reply for 2 s
  (`PUT /__embeddings_delay`, reset to 0 afterwards), which keeps that `finish` behind the
  subscription. Should it still happen, it is a harness race and the only retried case:
  the replay's status is already `end`, or the run is still going but that `finish` was
  already replayed. `test_sse.py` detects it as soon as the status event arrives, then
  starts a fresh run with a fresh ticket (at most three attempts, counted in
  `sse_live_attempts`, with a warning when above one). Any other problem (an error status,
  missing live events, wrong order, timeouts) fails on the first attempt.
- **The SSE stream can deliver the `end` status before `graph_end`.** The status reaches the stream
  in one Redis hop (crew to the status channel), messages in two (crew to Django to the update
  channel), so a client may see `end` before the run's last messages. `test_sse.py` therefore
  does not assert the order between `graph_end` and `end`.
- **`load` tests run last.** A hook in `conftest.py` moves them to the end, because the parallel
  batch can leave the shared sandbox venv broken for every later python run (the race above).
  `--ff` / `--nf` reorder after the hook, and xdist (`-n`) breaks "last"; do not use them.
- **The first two python runs after a reset each build a venv** (about 35 s each). Installing
  the shared local libraries changes their content fingerprint, so the second run computes a
  new venv hash. Later runs reuse that venv and take about 1–2 s.

## CI

`.github/workflows/e2e.yml` runs the API tests on a GitHub-hosted runner. It is manual only, and
it is not a required check. The browser journeys (marker `ui`) are local only: CI deselects them
and installs no browser; run them with `make e2e` or `make e2e-ui`.

### Starting a run

Actions → **e2e** → **Run workflow**, pick the branch in "Use workflow from", fill the inputs.
From a terminal:

```bash
gh workflow run e2e.yml --ref <branch>                                   # build images
gh workflow run e2e.yml --ref <branch> -f images=existing -f image_tag=e2e-1a2b3c4
gh workflow run e2e.yml --ref <branch> -f pytest_args='-m "not ui and not load"'
```

| Input | Default | Meaning |
|---|---|---|
| `images` | `build` | `build`: build and push every image as `ghcr.io/epicstaff/<service>:e2e-<sha7>` first (15–25 min). `existing`: skip the build and pull `image_tag`. |
| `image_tag` | empty | Only with `images=existing`. Best is the `e2e-<sha7>` of an earlier run on the same commit. `latest` or a branch slug also work, but then the images and the checked-out compose file and tests can come from different commits. |
| `pytest_args` | empty | Added to the pytest command, e.g. `-k sse`. A `-m` replaces CI's `-m "not ui"`, so keep it in: `-m "not ui and not load"`. |

A new run on the same branch cancels the one still running.

### What it does

1. Builds the images (unless `images=existing`).
2. Frees disk space and reads the runner's Landlock ABI. Below 6 (Linux 6.12) it sets
   `SANDBOX_REQUIRE_SIGNAL_ISOLATION=false`, the same fix as in
   [Troubleshooting](#troubleshooting); otherwise every python run would be refused.
3. Generates `src/.env`, pulls the images, runs `$DC up -d` with the same `DC` as above.
4. Waits with `wait_for_stack.py` and the container check (10 min at most), then fails at once
   if the sandbox log says executions "will be refused".
5. Runs the API tests (`-m "not ui"`), then always collects logs and stops the stack.

### Reading the results

- **Job summary** (the run's page): commit, image tag, kernel, Landlock ABI and the sandbox
  flag; passed / failed / skipped per test file; the timings table.
- **Artifacts** (kept 7 days):
  - `e2e-reports`: `junit.xml`, `timings.json`, `stack_ready.json`;
  - `e2e-logs`: `ps.txt` (`$DC ps -a`) and one `<service>.log` per service.
- Where a red run usually fails:
  - **Pull images**: the tag does not exist. Run with `images=build`.
  - **Wait for the stack**: the last line names the check. `crashed: <service> ...` means that
    container's log in `e2e-logs` has the cause.
  - **Run e2e tests**: a test failed. Its output is in the step log; the service logs are in
    `e2e-logs`.

`e2e-*` images older than 14 days are deleted by `ghcr-cleanup.yml`, like the images of deleted
branches. Its weekly run only reports them until the repository variable `GHCR_CLEANUP_DELETE` is
`true`.

Running on pull requests or making it a required check is a later step.
