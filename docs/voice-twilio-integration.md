# Voice & Twilio Integration

This document covers the end-to-end implementation of voice call handling via Twilio MediaStream and browser WebSocket realtime conversations, including the frontend configuration UI, Django backend API, and the FastAPI realtime audio bridge.

For provider-specific audio routing and adapter internals see [realtime-providers.md](realtime-providers.md).

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Setup & Configuration](#setup--configuration)
4. [Data Model](#data-model)
5. [Django Backend API](#django-backend-api)
6. [FastAPI Realtime Service](#fastapi-realtime-service)
7. [Audio Bridge: VoiceCallService](#audio-bridge-voicecallservice)
8. [RealtimeAgentChatData Contract](#realtimeagentchatdata-contract)
9. [Cache Invalidation Flow](#cache-invalidation-flow)
10. [Troubleshooting](#troubleshooting)

---

## Overview

The voice feature allows an agent definition with realtime settings (`RealtimeAgentDefinition`) to answer inbound phone calls routed through Twilio and to hold live voice conversations in the browser. When a user calls the configured Twilio phone number:

1. Twilio sends a webhook `POST /voice/{channel_token}` to the realtime service.
2. The realtime service returns TwiML directing Twilio to open a MediaStream WebSocket at `/voice/{channel_token}/stream`.
3. `VoiceCallService` bridges g711-ulaw audio between Twilio and the configured AI realtime provider.

Browser conversations follow the same session bootstrap (`POST /init-realtime/` → `connection_key` → `WS /realtime/`) without the Twilio step.

The feature is configured on the **Voice / Twilio** page of Settings (**Voice Channels**). Each channel gets its own Twilio account, phone number, and assigned agent — a deployment can run many channels simultaneously.

---

## Architecture

```
Browser (UI)
  └─ Settings → Voice / Twilio
       ├─ Channel + Twilio config → Django (realtime-channels/, twilio-channels/)
       └─ Webhook setup          → Django (twilio/configure-webhook/)

Twilio
  └─ Inbound call
       ├─ POST /voice/{token}          → FastAPI (webhook + TwiML response)
       └─ WS   /voice/{token}/stream   → FastAPI (audio bridge)

Browser (chats page)
  └─ POST /init-realtime/ → Django → Redis pub/sub → WS /realtime/

FastAPI (realtime service)
  ├─ /voice/{token}/stream
  │    ├─ Resolves agent from RealtimeChannel via Django API
  │    ├─ Calls init-realtime to create a session
  │    ├─ Polls ConnectionRepository for agent config (via Redis pub/sub)
  │    └─ VoiceCallService: bridges Twilio audio ↔ AI realtime provider
  └─ /realtime/
       └─ ConversationService: browser WebSocket ↔ AI realtime provider

Django
  ├─ GET/POST/PATCH /realtime-channels/  — RealtimeChannel CRUD
  ├─ GET/POST/PATCH /twilio-channels/    — TwilioChannel CRUD
  ├─ GET/POST/PATCH /openai|elevenlabs|gemini-realtime-configs/
  ├─ GET  /twilio-channels/phone-numbers/ — proxy to Twilio REST API
  ├─ POST /twilio/configure-webhook/     — sets VoiceUrl on a Twilio number
  └─ POST /init-realtime/               — creates session, publishes to Redis
```

---

## Setup & Configuration

### Prerequisites

| Requirement | Notes |
|---|---|
| Voice enabled | `REALTIME_ENABLED=true` and `realtime` in `COMPOSE_PROFILES`; without the first, the voice API and routes answer 404 |
| Twilio account | Account SID + Auth Token |
| Twilio phone number | Must support inbound voice |
| Public https address | `WEBHOOK_PUBLIC_BASE_URL` set to a public https address that reaches EpicStaff's nginx, so Twilio can call `/voice/` |
| Provider config | `OpenAIRealtimeConfig`, `ElevenLabsRealtimeConfig`, or `GeminiRealtimeConfig` with an API key secret and `model_name` |
| `RealtimeAgentDefinition` | Must have exactly one provider config FK set |

### Step-by-step

1. **Create a provider config** — in Settings → AI Models create a Voice configuration, pick a provider (OpenAI / ElevenLabs / Gemini), set the API key secret (`api_key_secret_id`) and `model_name`. Saved to `/<provider>-realtime-configs/`.

2. **Attach the config to a `RealtimeAgentDefinition`** — set exactly one of `openai_config` / `elevenlabs_config` / `gemini_config` on the agent definition's realtime settings (`/realtime-agent-definitions/`). Also set `voice`, and optionally `wake_word` / `stop_prompt`.

3. **Set the public address** — `WEBHOOK_PUBLIC_BASE_URL` must be a public https address, or configure webhook is refused and the channel reports why in `voice_url_error`. Required for Twilio calls to reach the realtime service.

4. **Add a channel** — in Settings → Voice / Twilio click **Create channel**: set a name, `channel_type = twilio`, assign the `realtime_agent_definition`, and enter Twilio credentials (`account_sid`, `auth_token_secret_id` referencing a `Secret`, `phone_number`). The server generates the `token`; the channel's address is `voice_url` (`{WEBHOOK_PUBLIC_BASE_URL}/voice/{token}`). A channel uses no webhook trigger.

5. **Configure the webhook** — the dialog calls `POST /twilio/configure-webhook/` on save, which sets the Twilio number's `VoiceUrl` to `{WEBHOOK_PUBLIC_BASE_URL}/voice/{token}`. Can also be set manually in the Twilio console.

6. **Make a call** — dial the Twilio number. Twilio POSTs `POST /voice/{token}` → realtime service returns TwiML → Twilio opens `WS /voice/{token}/stream` → `init-realtime` session → `VoiceCallService` bridges audio to the AI provider. Recordings and end metadata are written back to Django on disconnect.

7. **Browser test** — in the chats page select the agent and connect. The browser path uses `POST /init-realtime/` + `WS /realtime/` without Twilio.

---

## Data Model

Model files:
- `src/django_app/realtime/models/channel_models.py` — `RealtimeChannel`, `TwilioChannel`
- `src/django_app/realtime/models/realtime_models.py` — provider configs, `RealtimeAgentDefinition`, `RealtimeAgentChat`, `ConversationRecording`

### `RealtimeChannel` (`db_table = "realtime_channel"`)

| Field | Type | Description |
|---|---|---|
| `name` | CharField(250) | Display name |
| `channel_type` | CharField(50) choices | `"twilio"` (default). Future: whatsapp, telegram |
| `token` | UUIDField | Auto-generated UUID, unique, not editable. Used in all webhook URLs |
| `realtime_agent_definition` | FK → `RealtimeAgentDefinition` | `SET_NULL` nullable. The agent that handles calls on this channel |
| `is_enabled` | BooleanField | default `True` |

### `TwilioChannel` (`db_table = "twilio_channel"`)

| Field | Type | Description |
|---|---|---|
| `channel` | OneToOneField → `RealtimeChannel` | **Primary key** (`primary_key=True`). `CASCADE`, `related_name="twilio"` |
| `account_sid` | CharField(255) | Twilio account SID |
| `auth_token_secret` | FK → `Secret` | `SET_NULL` nullable. Twilio auth token is no longer stored as plaintext — it's resolved through `Secret` at the point of use (e.g. to validate `X-Twilio-Signature`) |
| `phone_number` | CharField(50) | nullable, unique among channels not in the recycle bin, E.164 format e.g. `+15551234567` |

The address Twilio calls is not stored: `RealtimeChannel.voice_url` builds it as `{WEBHOOK_PUBLIC_BASE_URL}/voice/{token}` (`None` when the setting is empty), and the API returns it as `twilio.voice_url`, with `twilio.voice_url_error` saying why Twilio cannot reach it (`None` when it can). The media stream URL `wss://{host of voice_url}/voice/{token}/stream` is not stored either.

### Provider config models

**`OpenAIRealtimeConfig`** (`db_table = "openai_realtime_config"`):

| Field | Default |
|---|---|
| `custom_name` | — |
| `api_key_secret` | null (FK → `Secret`) |
| `model_name` | `"gpt-realtime-1.5"` |
| `base_url` | null (an OpenAI-compatible server) |
| `transcription_model_name` | `"gpt-transcribe"` |
| `transcription_api_key_secret` | null (FK → `Secret`) |
| `voice_recognition_prompt` | null |

**`ElevenLabsRealtimeConfig`** (`db_table = "elevenlabs_realtime_config"`):

| Field | Default |
|---|---|
| `custom_name` | — |
| `api_key_secret` | null (FK → `Secret`) |
| `model_name` | `"eleven_turbo_v2_5"` |
| `language` | null (ISO-639-1, e.g. `en`) |

**`GeminiRealtimeConfig`** (`db_table = "gemini_realtime_config"`):

| Field | Default |
|---|---|
| `custom_name` | — |
| `api_key_secret` | null (FK → `Secret`) |
| `model_name` | `"gemini-3.1-flash-live-preview"` |
| `voice_recognition_prompt` | null |

### `RealtimeAgentDefinition` (`db_table = "realtime_agent_definition"`)

| Field | Notes |
|---|---|
| `agent_definition` | OneToOneField → `agents.AgentDefinition`, `primary_key=True`, `related_name="realtime_agent"` |
| `wake_word` | null: no wake word. Works only with an OpenAI config that has a transcription API key |
| `stop_prompt` | null |
| `language` / `voice_recognition_prompt` | null |
| `voice` | default `""`: the provider's default voice |
| `openai_config` | FK → `OpenAIRealtimeConfig`, nullable |
| `elevenlabs_config` | FK → `ElevenLabsRealtimeConfig`, nullable |
| `gemini_config` | FK → `GeminiRealtimeConfig`, nullable |

**At most one** provider config FK may be set — enforced in `clean()` and in the serializer. Helpers: `active_provider_config` → returns the non-null config; `provider_name` → `"openai"` / `"elevenlabs"` / `"gemini"` / `None`.

### `RealtimeAgentChat` — session snapshot

Created once per call/conversation; captures the agent's config at session start so later edits don't affect a live call. Key fields: `rt_agent_definition` (FK, SET_NULL), `connection_key` (TextField), `created_at`, `ended_at`, `duration_seconds`, `end_reason` (`completed` / `error` / `cancelled` / `timeout`), `wake_word` / `stop_prompt` / `voice`, `language` / `voice_recognition_prompt`, `input_audio_format` / `output_audio_format` (`pcm16` / `g711_ulaw` / `g711_alaw`, default `pcm16`), and nullable FK snapshots `openai_config` / `elevenlabs_config` / `gemini_config`.

### `ConversationRecording`

| Field | Notes |
|---|---|
| `rt_agent_chat` | FK → `RealtimeAgentChat`, CASCADE |
| `file` | `upload_to="recordings/%Y/%m/%d/"` |
| `recording_type` | `inbound` (user audio) / `outbound` (agent audio) |
| `audio_format` | default `"wav"` |
| `duration_seconds` | nullable |
| `file_size` | nullable |
| `created_at` | auto_now_add |

Only the realtime service creates recordings: `POST /conversation-recordings/` requires the SYSTEM API key, and any other caller (a JWT session or a USER API key) gets 403. The file must be a WAV of at most `MAX_VOICE_RECORDING_SIZE` (default `22mb`), or the API answers 400. realtime reads the same variable and caps each call direction's audio at that size less the 44-byte WAV header (`MAX_RECORDING_AUDIO_BYTES` in `src/realtime/core/config.py`), so its file always fits. At the default, that is about 48 minutes of 8 kHz µ-law audio per direction.

The file lives on django_app's media volume exactly as long as its row: deleting a recording, directly or through its chat, removes the file once the deletion commits (`realtime/signals.py`). An organization delete removes its recordings' files inside its transaction, before any row goes, and is refused if one cannot be deleted (`RealtimeOrganizationDeletion.sweep` in `realtime/services/organization_deletion.py`). No URL serves the media volume, not even with `DJANGO_DEBUG` on.

---

## Django Backend API

Base path: `/api/`. Router in `src/django_app/realtime/urls.py`; viewsets in `realtime/views.py`; serializers in `realtime/serializers/realtime_serializers.py`.

### `GET|POST|PATCH|PUT|DELETE /realtime-channels/`

Full `ModelViewSet`, scoped to the active organization. Permission: the `Voice` permission of the action (`HasOrgPermission`).

Filterable: `realtime_agent_definition`, `channel_type`, `is_enabled`, `token`. The FastAPI service resolves a channel through `GET /realtime-channels/lookup-by-token/?token=...` instead, which needs the SYSTEM API key and finds enabled channels only.

Read serializer expands `twilio` inline (`_TwilioChannelReadSerializer`), with the read-only `voice_url` and `voice_url_error`. The by-token lookup returns the same two fields under `twilio`, plus the sealed `auth_token`.

Example response item:
```json
{
  "id": 12,
  "name": "Support line",
  "channel_type": "twilio",
  "token": "f2c1...uuid",
  "realtime_agent_definition": 7,
  "is_enabled": true,
  "twilio": {
    "channel": 12,
    "account_sid": "AC...",
    "auth_token_secret_id": 7,
    "phone_number": "+15551234567",
    "voice_url": "https://epicstaff.example.com/voice/f2c1...uuid",
    "voice_url_error": null
  }
}
```

Create request: `{ "name", "channel_type": "twilio", "realtime_agent_definition": <id|null>, "is_enabled": true }`. `token` is server-generated.

---

### `GET|POST|PATCH|PUT|DELETE /twilio-channels/`

Full `ModelViewSet`. PK is `channel` (the `RealtimeChannel` id).

`create()` is an **upsert** — if a `TwilioChannel` already exists for the posted `channel` id, it is updated and returned with `200 OK`.

**Permission:** Creating a new channel requires `Voice: CREATE`. Updating an existing channel (upsert) requires both `Voice: CREATE` and `Voice: UPDATE`. A request attempting to upsert a channel belonging to another org returns `404 Not Found` (before the UPDATE permission check).

Request body:
```json
{ "channel": 12, "account_sid": "AC...", "auth_token_secret_id": 7, "phone_number": "+15551234567" }
```

`auth_token_secret_id` (source `auth_token_secret`) points at a pre-existing
`Secret` holding the plaintext Twilio auth token — the token itself is never
accepted or returned as plaintext through this endpoint. Responses carry the
read-only `voice_url` and `voice_url_error`; a `webhook_trigger` sent in a write is
ignored. Detail routes are keyed by `channel` id, e.g. `PATCH /twilio-channels/12/`.

A new `phone_number` must be in E.164 format and belong to the Twilio account: the server asks
Twilio with the channel's own credentials before saving it. A refusal is a `400` on the field
to fix; `503` (`twilio_unavailable`) means Twilio gave no answer and nothing was saved.

Choosing or changing `auth_token_secret_id` needs the `Use` permission on Secrets, including
through the upsert in `create()`; a resend of the stored value does not. A denial is a `400`
whose `message` names `auth_token_secret_id`. The channel has no destination rule: the token
verifies the signature of Twilio's inbound requests and is sent only to Twilio's own API (webhook
setup and the phone number ownership check), whose host is fixed.

---

### Provider config endpoints

| Route | Description |
|---|---|
| `GET\|POST\|PATCH\|DELETE /openai-realtime-configs/` | Full CRUD for `OpenAIRealtimeConfig` |
| `GET\|POST\|PATCH\|DELETE /elevenlabs-realtime-configs/` | Full CRUD for `ElevenLabsRealtimeConfig` |
| `GET\|POST\|PATCH\|DELETE /gemini-realtime-configs/` | Full CRUD for `GeminiRealtimeConfig` |

---

### `GET /twilio-channels/phone-numbers/`

Proxies the Twilio REST API to list up to 100 incoming phone numbers of a Twilio account. Permission: `Voice: READ`.

Query parameters:

| Parameter | Description |
|---|---|
| `sid` | Twilio Account SID |
| `auth_token_secret_id` | Id of a `Secret` of the active organization that holds the Twilio auth token |

The server reads the auth token from the `Secret`; the client never sends the token itself.

**Response:**
```json
{ "results": [ { "sid": "PN...", "phone_number": "+15551234567", "friendly_name": "...", "voice_url": "" } ] }
```

Errors:
- `400` when `sid` or `auth_token_secret_id` is missing. The body names each missing parameter.
- `400` when `sid` is not a valid Twilio Account SID.
- `400` when `auth_token_secret_id` is not a secret of the active organization. An id of another organization gets the same answer as an unknown id.
- `400` when Twilio answers with an error status (for example, the SID and the auth token do not match; a Twilio server error also gives 400).
- `502` when Twilio cannot be reached or the call fails for another reason.

---

### `POST /twilio/configure-webhook/`

Sets the Twilio number's `VoiceUrl` to point to the channel's voice webhook.

**Request:**
```json
{ "phone_sid": "PN...", "channel_token": "<uuid>" }
```

Flow:
1. Look up the enabled `RealtimeChannel` by `token` (404 if not found or disabled, or if it doesn't belong to the active org).
2. Read the channel's Twilio credentials — 400 if `account_sid` is missing or `auth_token_secret_id` is `None`; the plaintext auth token is resolved on demand via `secret_resolver.resolve(...)`.
3. Check the address with `webhook_reachability.twilio_voice_url_error()`: 400 when `WEBHOOK_PUBLIC_BASE_URL` is not a public https address.
4. Take `webhook_url = channel.voice_url` (`{WEBHOOK_PUBLIC_BASE_URL}/voice/{channel_token}`) and POST to Twilio `IncomingPhoneNumbers/{phone_sid}.json` with `VoiceUrl` + `VoiceMethod=POST`. A Twilio error or no answer is a `502`.

**Response:** `{ "webhook_url": "..." }`.

---

### `POST /init-realtime/`

Bootstraps a realtime session. Used by both the browser path and the Twilio stream handler. Permission: `Agents: READ` in the active organization; the realtime service's SYSTEM API key needs no organization. Plugin credentials are refused.

**Request:**
```json
{ "agent_definition_id": <int, required>, "config": { ...optional overrides... } }
```

Flow (in `RealtimeService.init_realtime_agent_definition`):
1. Load `RealtimeAgentDefinition`, validate an `active_provider_config` exists.
2. Generate `connection_key` (uuid4), persist `RealtimeAgentChat` snapshot.
3. Build `RealtimeAgentChatData` via `RealtimeChatConverter.convert()`.
4. Apply the `config` overrides. Only `input_audio_format` and `output_audio_format` are accepted (the Twilio path sets them to `g711_ulaw`); any other key is ignored and logged.
5. Publish JSON to Redis channel `realtime_agents:schema`.

**Response `201`:** `{ "connection_key": "<uuid>" }`.

---

## FastAPI Realtime Service

File: `src/realtime/api/main.py`. Settings: `src/realtime/core/config.py`.

On startup: starts `redis_listener()` and `pending_connection_sweeper.run()` — both wrapped in `_run_forever()` (2s restart on crash).

`redis_listener()` subscribes to `"realtime_agents:schema"`, deserializes each message into `RealtimeAgentChatData`, stores in `ConnectionRepository` keyed by `connection_key` (dropped after 5 minutes if nobody connects). It also subscribes to `"realtime_channels:invalidate"` (see [Cache Invalidation Flow](#cache-invalidation-flow)).

### `POST /voice/{channel_token}` — Twilio webhook

Called by Twilio on an inbound call.

**Security:** Requests are validated using Twilio's `X-Twilio-Signature` header and the auth token resolved from `TwilioChannel.auth_token_secret`. Invalid signature → `403`. No auth token configured → `503` (fail closed). The URL for validation is the scheme and host of the channel's `voice_url` plus the request's path and query.

Flow:
1. `get_channel_config(token)` fetches `GET /realtime-channels/lookup-by-token/?token={token}` from Django (60s cache). An unknown or disabled channel, or no `realtime_agent_definition` in the result → `404`.
2. Computes the MediaStream WS URL as `wss://{host of voice_url}/voice/{token}/stream` from the channel's `voice_url` only. No `voice_url` → `503`.
3. Mints a single-use `stream_token` (`StreamTokenRepository.mint(bound_key=channel_token)`) and returns TwiML embedding it in a nested `<Parameter>`:
   ```xml
   <?xml version="1.0" encoding="UTF-8"?>
   <Response>
     <Connect>
       <Stream url="{voice_stream_url}">
         <Parameter name="stream_token" value="{stream_token}" />
       </Stream>
     </Connect>
   </Response>
   ```
   (The token is also appended as a `?stream_token=...` query param on the `<Stream url="...">` itself, but that is a harmless, best-effort fallback only — confirmed in production that Twilio does not forward `<Stream>` URL query parameters to the actual Media Stream WebSocket connection.)

### Media Stream WS auth: `stream_token` (`StreamTokenRepository`)

Twilio's Media Stream WebSocket leg carries none of Twilio's verifiable request headers (no `X-Twilio-Signature`), so — unlike the TwiML webhook above — the stream endpoint itself has no way to authenticate the caller from headers alone. This is closed with a short-lived, single-use token instead:

- **Minted** by the paired, signature-validated TwiML webhook handler (`_twilio_voice_webhook`) right before it builds the TwiML response, bound to the channel token (`stream_bound_key`).
- **TTL**: `STREAM_TOKEN_TTL_SECONDS` (`src/realtime/core/config.py`, fixed at 120 seconds).
- **Delivered** to the WS leg via the nested `<Parameter name="stream_token" value="...">` element — Twilio surfaces this inside the first `start` event's `customParameters`, which is why it can only be read *after* the WebSocket handshake, not used to gate `.accept()` itself. A `?stream_token=...` query string is honored only as a fallback (e.g. for direct test tooling), since Twilio does not reliably forward it.
- **Validated** in `_voice_stream_handler` immediately after accepting the socket and reading the first `start` message — `StreamTokenRepository.consume(token, bound_key=channel_token)` atomically checks and invalidates it (single-use, whether or not it's valid) before any Django (`init-realtime`), provider, or audio work happens. Missing/invalid/expired/already-used token → the socket is closed without ever reaching a live media bridge.

This closes what was previously an unauthenticated WebSocket route: before this token existed, any caller who guessed or observed a `channel_token` could open the Media Stream WS directly with no Twilio-side proof of origin.

### `WebSocket /voice/{channel_token}/stream` — Twilio MediaStream bridge

Twilio opens this WebSocket immediately after the TwiML response.

1. Resolve `(agent_definition_id, channel)` from token; close if no agent definition.
2. Accept the WebSocket, read the first Twilio frames (`connected` → `start`) to capture `streamSid`, then validate `stream_token` as described above — closing the connection here if it's missing, invalid, expired, or already used.
3. **POST `/init-realtime/`** with `{ "agent_definition_id", "config": { "input_audio_format": "g711_ulaw", "output_audio_format": "g711_ulaw" } }` → receives `connection_key`.
4. **Poll `ConnectionRepository`** up to 20× at 0.1s (≈2s) for the `RealtimeAgentChatData` delivered via Redis. Close WS if it never arrives.
5. Instantiate `VoiceCallService` and call `execute()`.

### `WebSocket /realtime/` — browser session

Auth via query params `token` (introspected against Django `/api/auth/introspect/`) and `connection_key`.

- Missing `token` or failed introspection → close `1008`.
- Missing `connection_key` → close `1008`.
- The user is not a member of the session's organization (and not a superadmin) → close `1008`.
- `ConnectionRepository.get_connection(connection_key)` returns `None` → close `1011`.
- Runs `ConversationService.execute()`. The wake word and the stop tool work only for `rt_provider == "openai"` with a transcription API key (`domain/services/wake_word.py`); other sessions stay in conversation mode.

### Per-channel config cache

`get_channel_config(channel_token)` results are cached in `_channel_cache` with **TTL = 60s**. Cache invalidation is push-based: Django publishes `{"token": "..."}` to `realtime_channels:invalidate` and the listener evicts that single entry.

### Relevant settings (`src/realtime/core/config.py`)

| Setting | Purpose |
|---|---|
| `REDIS_HOST` / `REDIS_PORT` / `REDIS_PASSWORD` | Redis connection |
| `REALTIME_AGENTS_SCHEMA_CHANNEL` | `"realtime_agents:schema"` — session snapshot channel |
| `REALTIME_CHANNELS_INVALIDATE_CHANNEL` | `"realtime_channels:invalidate"` — channel cache invalidation |
| `DJANGO_HOST` / `DJANGO_PORT` | derive `DJANGO_API_BASE_URL` |
| `INIT_API_URL` | `{DJANGO_API_BASE_URL}/init-realtime/` |
| `DJANGO_API_KEY` | sent as `X-API-Key` on all Django calls |
| `REALTIME_PERSIST_RAW_AUDIO` | default `false`: audio frames are not stored and audio fields are redacted in `realtime_session_items`; `true` stores events verbatim, one row per audio frame |

---

## Audio Bridge: VoiceCallService

**File:** `src/realtime/application/voice_call_service.py`

`VoiceCallService` bridges audio between Twilio and the AI realtime provider. It is **provider-agnostic** — all format conversion is handled inside provider adapters.

### Audio Flow

```
Twilio → /voice/{token}/stream (WS)
  │
  │  base64 g711-ulaw chunks (8 kHz)
  │  accumulated until ≥ 2000 bytes (MIN_CHUNK_SIZE)
  │
  ▼
client.send_audio(b64)          ← IRealtimeAgentClient
  │
  │  OpenAI:     pass through (g711_ulaw is native)
  │  ElevenLabs: ulaw → pcm16k inside adapter
  │  Gemini:     ulaw → pcm16k inside adapter
  │
  ▼
AI provider WebSocket

AI provider WebSocket
  │
  │  response.audio.delta event
  │  (adapter pre-converts output to g711_ulaw when is_twilio=True)
  │
  ▼
_send_audio_to_twilio()
  │
  ▼
Twilio MediaStream (base64 g711-ulaw 8 kHz)
```

### Interruption Handling

When the caller interrupts, the provider adapter emits `input_audio_buffer.speech_started` and `_clear_twilio_buffer()` sends a `clear` event to Twilio to stop playback of any buffered TTS audio, preventing the AI speaking over itself.

### Recording on Disconnect

On WebSocket close `VoiceCallService`:
1. Records `end_reason` (`completed` / `cancelled` / `error` / `timeout`; a call is ended after 30 minutes, `MAX_CALL_DURATION_SECONDS`).
2. Builds inbound and outbound µ-law WAV files from the accumulated audio buffers (`_build_ulaw_wav`). Each direction stops buffering at `MAX_RECORDING_AUDIO_BYTES`, so its WAV is at most `MAX_VOICE_RECORDING_SIZE`, with one warning; the rest of that direction is not recorded.
3. **POST `/conversation-recordings/`** for each file (with `connection_key`).
4. **POST `/realtime-agent-chats/end/`** with `duration_seconds` and `end_reason`.

### Factory / Provider Flag

`VoiceCallService` calls `factory.create(..., is_twilio=True)`. With `is_twilio=True` every adapter takes and returns `g711_ulaw`: OpenAI natively, ElevenLabs and Gemini by converting. `VoiceCallService` itself has zero `if provider == "..."` branches.

---

## RealtimeAgentChatData Contract

**File:** `src/shared/models/agents.py`

This Pydantic model is the **single payload** that crosses the Django → Redis → realtime service boundary. It is imported by both Django (`RealtimeService.publish_realtime_agent_chat`) and the realtime service (`redis_listener`, `ConnectionRepository`, `ConversationService`, `VoiceCallService`).

Because the same module is imported on both ends, the schema cannot drift silently — but adding a **required** field on one consumer without updating the model breaks Pydantic deserialization in the Redis listener, logged as `Error processing embedding:`.

Key fields and failure modes:

| Field | Source | What breaks if wrong |
|---|---|---|
| `connection_key` | `RealtimeAgentChat.connection_key` | Session never starts — browser closes `1011`; Twilio stream drops after ~2s poll |
| `rt_provider` (`openai`/`elevenlabs`/`gemini`) | active config FK via converter | Wrong adapter |
| `rt_model_name` (required) | active config `model_name` | Pydantic validation fails → snapshot never saved |
| `rt_api_key` | active config `api_key_secret`, sealed for transport | No secret set → `init-realtime` returns 400; wrong key → provider auth error |
| `input_audio_format` / `output_audio_format` | snapshot; overridden to `g711_ulaw` on Twilio path | Non-`g711_ulaw` on Twilio → garbled audio |
| `voice` | snapshot | Unsupported voice → provider error or silent fallback |
| `wake_word` / `stop_prompt` | snapshot | StopAgent / LISTEN wake-word never fires (OpenAI with a transcription API key only) |
| `language` | snapshot (ElevenLabs falls back to its config) | ElevenLabs language selection or OpenAI transcription language broken |
| `tools` | `RealtimeSurfaceService.resolve` | Tool not registered → "not found" at call time |

---

## Cache Invalidation Flow

```
User saves channel settings in UI
  │
  ▼
POST / PATCH / DELETE /realtime-channels/ or /twilio-channels/ (Django)
  │
  ├─ Saves to DB
  └─ on commit: publish("realtime_channels:invalidate", {"token": "<token>"})
         │        (realtime/services/channel_invalidation.py)
         ▼
  redis_listener (FastAPI)
  │  evicts that single entry from _channel_cache
         │
         ▼
  next call to /voice/{token} or /voice/{token}/stream
  fetches fresh channel config from Django
```

A new value for the channel's auth token secret publishes the same message. If the message is lost, the entry expires after the **60s TTL**.

---

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Call returns 404 at `/voice/{token}` | Channel has no `realtime_agent_definition` assigned, is disabled, or token is wrong. Check `GET /realtime-channels/?token=...` |
| 403 Invalid Twilio signature | The `Secret` referenced by `TwilioChannel.auth_token_secret` doesn't match the Twilio account's actual auth token; or Twilio calls a host other than the one in `WEBHOOK_PUBLIC_BASE_URL` (for example an old address). Run configure webhook again so the `VoiceUrl` in Twilio matches exactly |
| 503 at `/voice/{token}` | The channel has no `voice_url` (`WEBHOOK_PUBLIC_BASE_URL` is empty), or no readable Twilio auth token |
| Stream connects then drops after ~2s | `_voice_stream_handler` polled `ConnectionRepository` and never found the snapshot. Check that `redis_listener` is running (`redis_listener: connected to Redis` on startup), and that `init-realtime` succeeded. The agent must have a provider config |
| Stream WS closes immediately after `start` | `stream_token` missing/invalid/expired/already consumed. TTL is only `STREAM_TOKEN_TTL_SECONDS` (120s) — a long delay between the TwiML response and Twilio opening the Media Stream WS, or a retried/duplicated call to the TwiML webhook, can exhaust it before the stream connects |
| `init-realtime` returns 400 | `RealtimeAgentDefinition` has no `active_provider_config`, or `agent_definition_id` is invalid |
| Garbled phone audio | `input_audio_format` / `output_audio_format` not `g711_ulaw` on the Twilio path. The stream handler forces these via the `init-realtime` `config` override |
| Stale channel after edit | The invalidation message did not arrive: check Redis and `redis_listener`. The entry expires after 60s |
| Pydantic error in `redis_listener` | A required `RealtimeAgentChatData` field is missing, for example because django_app and realtime run different versions |
| Recordings or end metadata missing | `VoiceCallService` POSTs with `connection_key`; a refused recording is logged at error level and dropped. A missing `RealtimeAgentChat` row returns 400 on the recording and 404 on `end`: confirm the chat row exists. A 400 on `file` means the WAV was over the size limit or not a WAV |
| Phone numbers not loading in dialog | Account SID and Auth Token must both be set: the dialog sends them as `sid` and `auth_token_secret_id` to `GET /twilio-channels/phone-numbers/`, and the secret must belong to the active organization. Numbers are fetched lazily — open the dropdown to trigger. Cache resets when credentials change |
| Browser WS closes with `1011` | `connection_key` not found in `ConnectionRepository` — Redis snapshot never arrived. Check Redis connectivity and that `init-realtime` returned `201` before opening the WS |

