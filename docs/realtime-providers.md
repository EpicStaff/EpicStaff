# Realtime Provider Architecture

This document covers the multi-provider realtime AI system: its interface contract, how each provider is implemented, audio routing, tool calling, and how to add a new provider.

For Twilio-specific setup see [voice-twilio-integration.md](voice-twilio-integration.md).

---

## Table of Contents

1. [Overview](#overview)
2. [IRealtimeAgentClient interface](#irealtimeagentclient-interface)
3. [Provider Comparison](#provider-comparison)
4. [Audio Flow](#audio-flow)
5. [Tool Calling Flow](#tool-calling-flow)
6. [Factory: Adding a New Provider](#factory-adding-a-new-provider)
7. [Gemini-Specific: Session Reconnection](#gemini-specific-session-reconnection)
8. [Gemini-Specific: Tool Calling](#gemini-specific-tool-calling)
9. [Troubleshooting per Provider](#troubleshooting-per-provider)

---

## Overview

The realtime service bridges two WebSocket connections:

```
Browser / Twilio
      │  (audio + text events)
      ▼
ConversationService / VoiceCallService
      │
      ▼  factory.create(rt_provider="openai"|"elevenlabs"|"gemini")
IRealtimeAgentClient  ← single interface, three adapters
      │
      ▼
AI Provider WebSocket  (OpenAI / ElevenLabs / Gemini Live)
```

`VoiceCallService` and `ConversationService` contain **zero provider checks**. All format differences are encapsulated inside provider adapters.

---

## IRealtimeAgentClient interface

`domain/ports/i_realtime_agent_client.py`

Every provider adapter must implement:

| Method | When called | Notes |
|--------|-------------|-------|
| `connect()` | Before any other call | Opens WebSocket, performs handshake |
| `close()` | On session end or error | Must be idempotent |
| `handle_messages()` | Runs as `asyncio.Task` | Long-running receive loop |
| `process_message(msg)` | Browser → provider | Translates frontend events |
| `send_audio(ulaw8k_b64)` | Twilio audio chunk | Adapters convert from µ-law 8kHz |
| `send_conversation_item_to_server(text)` | LISTEN mode wake-word | Inject user text turn |
| `request_response(data)` | After sending text | No-op for auto-VAD providers |
| `on_stream_start()` | Twilio `start` event | OpenAI sends `response.create` |
| `call_tool(call_id, name, args)` | Tool call from provider | Execute + send result back |
| `replay_audio_buffer()` | After a reconnect | No-op unless the provider buffers user audio (Gemini) |

Properties: `stream_sid` (set by Twilio bridge), `is_twilio` (flag for audio format).

---

## Provider Comparison

| Feature | OpenAI | ElevenLabs | Gemini |
|---------|--------|-----------|--------|
| Default model | `gpt-realtime-1.5` | `eleven_turbo_v2_5` (TTS) + the agent's LLM | `gemini-3.1-flash-live-preview` |
| Input audio (Twilio) | g711_ulaw natively | µ-law → PCM 16k inside adapter | µ-law → PCM 16k inside adapter |
| Output audio (Twilio) | g711_ulaw natively | PCM 16k → µ-law 8k inside handler | PCM 24k → µ-law 8k inside handler |
| Turn detection | `server_vad` (explicit config) | Auto | Gemini auto-VAD |
| `request_response` | Sends `response.create` | No-op | No-op |
| `on_stream_start` | Sends `response.create` | No-op | No-op |
| Tool calling | ✅ Awaited inline | ✅ Awaited inline | ✅ Background task |
| Session reconnect inside the adapter | ❌ | Once, on close code 3000 (agent not found) | ✅ Auto-reconnect on server close |
| Session versioning | ❌ | ❌ | ✅ (`_session_version` counter) |
| Conversation kept on reconnect | ❌ | ❌ | ✅ Session resumption handle |
| Protocol | OpenAI Realtime API | ElevenLabs Conversational AI | Gemini Live API |

For browser sessions `ConversationService` also reconnects any provider whose session ended. A phone call has no such reconnect.

---

## Audio Flow

### Twilio → Provider (input)

```
Twilio MediaStream
  │  base64 g711-ulaw 8kHz chunks
  │  accumulated until ≥ 2000 bytes
  ▼
VoiceCallService._flush_audio()
  │
  ▼
client.send_audio(ulaw8k_b64)
  │
  ├─ OpenAI:    forwards as-is (g711_ulaw is native)
  ├─ ElevenLabs: audioop.ulaw2lin → ratecv 8k→16k → send as PCM
  └─ Gemini:    audioop.ulaw2lin → ratecv 8k→16k → send_realtime_input(PCM 16k)
```

### Provider → Twilio (output)

```
AI Provider audio output
  │
  ▼
ServerEventHandler.handle_event()  (per provider)
  │
  ├─ OpenAI:    response.audio.delta forwarded as-is (already g711_ulaw)
  ├─ ElevenLabs: PCM 16k → audioop.ratecv 16k→8k → audioop.lin2ulaw → base64
  └─ Gemini:    PCM 24k → audioop.ratecv 24k→8k → audioop.lin2ulaw → base64
  │
  ▼
on_server_event({"type": "response.audio.delta", "delta": <base64>})
  │
  ▼
VoiceCallService._send_audio_to_twilio()
```

The `is_twilio=True` flag tells each server event handler to convert output audio before dispatching.

---

## Tool Calling Flow

### OpenAI / ElevenLabs (inline / awaited)

```
Server event: function_call_arguments.done
  │
  ▼
ServerEventHandler.handle_event()
  │
  ▼  await client.call_tool(call_id, name, args)   ← blocks receive loop
ToolManagerService.execute()
  │  result
  ▼
client.send_function_result()
  │
  ▼
Receive loop resumes
```

### Gemini (background task)

```
Server event: tool_call
  │
  ▼
GeminiServerEventHandler._handle_tool_call()
  │
  ├─ asyncio.create_task(client.call_tool(...))   ← non-blocking; task held in _tool_call_tasks until done
  │     │
  │     ▼  (runs concurrently)
  │   ToolManagerService.execute() via Redis
  │     │  result
  │     ▼
  │   session version check  ← if session replaced: drop response
  │     │
  │     ▼
  │   _session.send_tool_response()  (try/except: session may close)
  │
  └─ Receive loop continues immediately (not blocked)
```

Tool calling in Gemini is non-blocking because:
1. The receive loop must stay active to receive `session_resumption_update` (the newest restore point) and `go_away`
2. The session may close during tool execution; the session-version guard detects this

---

## Factory: Adding a New Provider

**File:** `infrastructure/providers/factory.py`

1. Implement `IRealtimeAgentClient` in `infrastructure/providers/<name>/`.

   Required files:
   ```
   infrastructure/providers/newprovider/
   ├── __init__.py
   ├── newprovider_realtime_agent_client.py   ← implements IRealtimeAgentClient
   └── event_handlers/
       ├── __init__.py
       ├── newprovider_client_event_handler.py
       └── newprovider_server_event_handler.py
   ```

2. Add a branch in `factory.py`:

   ```python
   if config.rt_provider == "newprovider":
       from infrastructure.providers.newprovider.newprovider_realtime_agent_client import (
           NewProviderRealtimeAgentClient,
       )

       client = NewProviderRealtimeAgentClient(
           api_key=rt_api_key,  # config.rt_api_key, decrypted at the top of create()
           connection_key=config.connection_key,
           on_server_event=on_server_event,
           tool_manager_service=tool_manager_service,
           rt_tools=rt_tools,
           instructions=instructions,
           org_id=config.org_id,
           user_id=config.user_id,
       )
       client.is_twilio = is_twilio
       client.on_usage = on_usage
       return client
   ```

3. Use lazy import (inside the `if` block) to avoid import errors when the provider's SDK is not installed.

4. Add tests in `tests/infrastructure/providers/test_newprovider_*.py`.

5. Add a factory test in `tests/infrastructure/test_factory.py`:
   ```python
   @patch("infrastructure.providers.newprovider.newprovider_realtime_agent_client.SomeSDK")
   def test_create_newprovider(mock_sdk):
       result = _create(_make_config(rt_provider="newprovider"))
       assert type(result).__name__ == "NewProviderRealtimeAgentClient"
   ```

6. On the Django side the provider needs its own config model and a branch in `RealtimeChatConverter.convert()` (`src/django_app/realtime/services/chat_converter.py`), which sets `rt_provider`.

### Checklist for a correct adapter

- [ ] `close()` is idempotent (second call is a no-op)
- [ ] `send_audio()` guards against `_session is None`
- [ ] `call_tool()` has try/except around the network send
- [ ] Server event handler converts output audio to µ-law 8kHz when `is_twilio=True`
- [ ] `handle_messages()` handles `asyncio.CancelledError` (task cancellation on call end)
- [ ] The client has a `server_event_handler` with a `reset()` method: `ConversationService` calls it before a reconnect

---

## Gemini-Specific: Session Reconnection

### Why Gemini reconnects

Gemini closes a Live connection from its side. It may first send `go_away` with the time left; then it closes the WebSocket. Without reconnection, the call would drop.

The end of `receive()` is not the end of the session: the SDK ends it after every `turn_complete`, so it is called again for each turn. Only the WebSocket's `ConnectionClosed` marks the end.

### Reconnection flow

```
ConnectionClosed while receiving
  │
  ├─ INFO: "Gemini: session closed after N messages (code=..., reason=...)"
  │
  ▼
handle_messages() reconnect block:
  await self.close()
  self.server_event_handler.reset()
  await self.connect()               ← resumes with the stored handle; _session_version += 1
  await self.replay_audio_buffer()   ← browser audio only; Twilio audio is not buffered
  INFO: "Gemini: session reopened after a server close"
  │
  ▼
New receive() loop starts
```

`connect()` retries transient failures and gives up after 15 seconds. After 3 reconnects in a row whose sessions closed without a single message, `handle_messages()` stops.

If `connect()` raises `asyncio.CancelledError` (call ended while reconnecting), the loop exits cleanly.

### Context preservation across sessions

Gemini restores the conversation itself. It sends `session_resumption_update` messages with a handle, and the client stores the newest one (`_resumption_handle`). `connect()` passes the stored handle in the session config.

When there is no handle, Gemini refuses it, every attempt to resume fails, or the resumed session closes before Gemini confirms it, the new session starts from the configured instructions alone: the earlier conversation is lost. The conversation is never replayed as text in the system instruction.

### Race condition protection

When the call ends (Twilio WebSocket closes) while a reconnect is in progress:

```
handle_messages (task)          VoiceCallService.execute (main coro)
─────────────────────           ──────────────────────────────────
  await self.close()              iter_text() raises ConnectionClosedOK
  await self.connect()    ←──     except → finally: message_task.cancel()
  CancelledError caught               await message_task  ← waits for task exit
  finally:                            await rt_agent_client.close()  ← safe now
  await self.close()
```

`await message_task` in `voice_call_service.execute` is critical — without it, two `close()` calls race on `_session_cm.__aexit__()`.

`close()` is protected by `asyncio.Lock` so concurrent calls are serialized.

---

## Gemini-Specific: Tool Calling

### Session version guard

Every reconnect increments `_session_version`. When `call_tool()` starts executing it captures the current version:

```python
session_version = self._session_version

result = await tool_manager_service.execute(...)  # may take 1-2 seconds

if self._session_version != session_version:
    # Session was replaced while tool was running
    # The new session has no pending tool call — drop the response
    return
```

This prevents sending a tool response to a session that didn't request it (which would cause a Gemini protocol error).

### What happens when session closes mid-tool

```
msg #5: tool_call received
  │
  ├─ asyncio.create_task(call_tool("ls", {command: "ls"}))   ← held in _tool_call_tasks
  │     └─ tool starts executing concurrently
  │
  ├─ receive loop continues: msg #6, #7, ... #25
  │
  ▼
WebSocket closes (server closes session)
  │
  ▼  reconnect starts
close()  →  connect()  →  _session_version += 1
  │
  │  tool execution completes
  ▼
call_tool: session_version check fails → tool response dropped (it is not stored anywhere)
  │
  ▼
the resumed session knows the conversation up to its handle, not the tool result
  │
  ▼
Gemini may issue the tool call again if needed
```

---

## Troubleshooting per Provider

### OpenAI

| Symptom | Cause |
|---------|-------|
| `websockets.exceptions.ConnectionClosedError` during call | Network issue or OpenAI session expired (max ~15 min) |
| No audio output on Twilio | `output_audio_format` not set to `g711_ulaw`; factory forces this when `is_twilio=True` |
| Tool calls not working | `arguments` field must be valid JSON; verify `response.function_call_arguments.done` event |

### ElevenLabs

| Symptom | Cause |
|---------|-------|
| `EL Provisioner: POST agent create failed` in the log | `ElevenLabsAgentProvisioner` could not create the agent; check API key and agent config |
| Distorted Twilio audio | PCM→µ-law conversion uses `audioop`; ensure audio chunks are 16-bit mono |
| Interruptions not clearing Twilio buffer | ElevenLabs sends `interruption`; the adapter turns it into `input_audio_buffer.speech_started`, which `VoiceCallService._handle_provider_event` handles |

### Gemini

| Symptom | Cause |
|---------|-------|
| `Gemini: session closed after N messages` (INFO) | Normal: Gemini closed the connection. Reconnect is automatic. |
| `anext(): asynchronous generator is already running` | Two concurrent `close()` calls. `asyncio.Lock` in `close()` serializes them; warning is benign. |
| Tool response dropped (`session was replaced`) | Session closed during tool execution. The result is lost; the model may call the tool again. |
| `Gemini: voice 'X' is not in the catalog, using Puck` | Voice name not in the `gemini` list of `src/shared/realtime_voices.json` (`GET /api/realtime-voices/`). |
| Model not found error on connect | Preview models (`gemini-3.1-flash-live-preview`) may not be available in all regions or may be deprecated. Use another model that `GET /api/realtime-models/` lists. |
| `Gemini: 4 sessions in a row closed before any message, not reopening` | Gemini closes every session it opens. Check the close code and reason logged before it. |
