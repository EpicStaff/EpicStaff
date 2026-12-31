# SSE Authentication — Frontend Migration Guide

**Audience:** frontend developers.
**Scope:** all `text/event-stream` (SSE) endpoints — `run-session` live stream (`/api/run-session/subscribe/<session_id>/`), flow-assistant conversation stream (`/api/flow-assistants/<graph_id>/conversations/<conversation_id>/stream/`), approval request events (`/api/approval-requests/subscribe/<org_id>/`), and any future SSE route.

---

## Why

`EventSource` (the browser's SSE client) **cannot attach custom headers**. That means JWT bearer tokens cannot be sent the way they are on normal API calls. To authenticate an SSE connection we use a short-lived, single-use ticket passed as a `?ticket=` query parameter.

Tickets are:

- **Short-lived** — 30 seconds (hardcoded in `settings.SSE_TICKET_TTL`).
- **Single-use** — consumed the first time the SSE connection is opened with them. Reconnects require a fresh ticket.
- **Resolves to a user** — each ticket maps to the user who requested it. A ticket requested with a user API key also carries the key's organization, and the stream then refuses any row of another organization like a missing one (`404`). Possession of the ticket is the whole check: the server does not compare whoever presents the ticket with the user who requested it, so treat a ticket like a bearer token until it is consumed.
- **Stored in Redis** — the ticket itself is an opaque random string; no user info is encoded in it.

---

## New endpoint

### `POST /api/auth/sse-ticket/`

- **Auth:** standard JWT via `Authorization: Bearer <access>`. Also accepts a
  user API key (`X-Api-Key`) — the ticket then resolves to the key's owner
  and streams only rows of the key's organization;
  see [api_keys.md](api_keys.md#sse-tickets-with-an-api-key).
- **Body:** none.
- **Response 200:**
  ```json
  { "ticket": "2f9a8c...opaque-random...", "expires_in": 30 }
  ```

`expires_in` is seconds until expiry.

---

## Updated SSE flow

### 1. Before opening an `EventSource`, fetch a ticket

```js
async function fetchSseTicket(accessToken) {
  const r = await fetch("/api/auth/sse-ticket/", {
    method: "POST",
    headers: { Authorization: `Bearer ${accessToken}` },
  });
  if (!r.ok) throw new Error(`sse-ticket failed: ${r.status}`);
  const { ticket, expires_in } = await r.json();
  return { ticket, expiresIn: expires_in };
}
```

### 2. Open the SSE connection with the ticket appended

```js
async function openSessionStream(sessionId, accessToken) {
  const { ticket } = await fetchSseTicket(accessToken);
  const url = `/api/run-session/subscribe/${sessionId}/?ticket=${encodeURIComponent(ticket)}`;
  return new EventSource(url);
}
```

### 3. On reconnect, fetch a fresh ticket

`EventSource` automatically retries on disconnect. Since the original ticket was consumed on the first successful connect, the retry will fail with `401 invalid_sse_ticket`. To handle this cleanly, close the old stream on error and open a new one with a new ticket:

```js
function connectWithAutoReconnect(sessionId, accessToken) {
  let es;
  let backoffMs = 1000;

  const connect = async () => {
    try {
      es = await openSessionStream(sessionId, accessToken);

      es.onopen = () => {
        backoffMs = 1000;
      };

      es.onerror = () => {
        es.close();
        // jittered exponential backoff up to 30s
        const delay = Math.min(backoffMs + Math.random() * 500, 30_000);
        backoffMs = Math.min(backoffMs * 2, 30_000);
        setTimeout(connect, delay);
      };

      // hook your own handlers for message/status/memory/fatal-error
    } catch (err) {
      setTimeout(connect, backoffMs);
      backoffMs = Math.min(backoffMs * 2, 30_000);
    }
  };

  connect();
  return () => es && es.close();
}
```

### 4. When the access token expires, refresh it *before* fetching the next ticket

If `POST /api/auth/sse-ticket/` returns `401`, the JWT is expired. Call `POST /api/auth/refresh/`, store the new access token, then retry the ticket request.

---

## Error shapes

| Status | Body | When |
|---|---|---|
| 401 | `{"type": "client_error", "errors": [{"code": "invalid_sse_ticket", "detail": "Invalid or expired SSE ticket.", "attr": null, "context": null}]}` | Missing, expired, or already-consumed ticket on an SSE URL. |
| 403 / 404 | the same shape, with the refusal's own `code` (`permission_denied`, `session_not_found`, `organization_not_found`, `not_found`) | The ticket is valid, but its user may not read what the stream shows. |
| 401 | the same shape, `code` `token_not_valid` or `not_authenticated` | Bad JWT on `/api/auth/sse-ticket/`. |

The `text/event-stream` handshake never starts when the ticket is rejected; you get a normal JSON response with HTTP 401.

---

## Don't do these

- ❌ Don't pass the JWT itself as a query parameter. It ends up in server access logs and browser history.
- ❌ Don't cache tickets in `localStorage` / IndexedDB — they're single-use and very short-lived.
- ❌ Don't reuse a ticket across multiple `EventSource` instances — only the first one will authenticate.
- ❌ Don't skip the `onerror` → re-ticket path; without it a single network blip kills the stream forever.

---

## Server config knobs

| Setting | Value | Effect |
|---|---|---|
| `SSE_TICKET_TTL` | `30` (hardcoded in `django_app/settings/base.py`) | How long a freshly issued ticket is valid before consume. |

Tickets are stored in Redis via the raw `django_redis` client under the `rbac:sse_ticket:<sha256-of-token>` key. Redis holds only the SHA-256 digest of the ticket, never the ticket itself, so read access to Redis yields no replayable credential. The stored value is the user id, or `<user id>:<organization id>` for a ticket requested with a user API key. Consume hashes the incoming ticket and uses `GETDEL` (Redis 6.2+) so get-and-delete is atomic — two simultaneous consumers cannot both succeed. They are not persisted to the database.

