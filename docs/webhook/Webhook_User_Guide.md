🚀 Webhook User Guide
This guide explains how to use Webhook Triggers to start your graphs from
external applications or services.

How to Set Up Your Webhook
--------------------------
The process involves two main steps:

1. In the Graph Editor: Add and configure the `WebhookTriggerNode` and select
   your desired Tunnel Configuration (for example, an Ngrok domain/token).
2. In your external service: Get the public URL and send data to it.

Step 1: Add and Configure the WebhookTriggerNode
------------------------------------------------
1. Open the graph you want to trigger.
2. From the node menu, find and drag a `WebhookTriggerNode` onto your canvas.
3. Link your Tunnel Configuration:
   - Choose an existing Ngrok configuration (with your specific domain and
     auth token) to associate with this webhook.
4. Set the node as the entrypoint for your graph.
5. Select the node to configure its built‑in Python code (if applicable).
6. Connect the `WebhookTriggerNode` to the next node in your workflow.

Step 2: Get Your Public Webhook URL
-----------------------------------
The webhook service generates a unique public URL dynamically based on the
Ngrok configuration you linked.

1. **Find your Base URL**  
   - Because the system supports multiple tunnels concurrently, your Base URL
     corresponds to the domain configured in your selected Ngrok configuration  
     (for example, `https://your-custom-domain.ngrok.app`).

2. **Find your Path**  
   - Requests are routed by `WebhookTrigger.path`, not by the node's numeric
     ID -- there is no trigger/node ID anywhere in the URL. The path is a
     string you assign when creating the webhook trigger, and it doubles as
     your only routing secret: it's intentionally unguessable, and should be
     treated the same way you'd treat a Stripe or GitHub webhook URL (don't
     share it or log it anywhere public).
   - You can find the current path -- and the full ready-to-use address, as
     `live_url` -- on the node's webhook trigger details in the graph editor
     or via the API.

3. **Combine them**  
   - Your final public webhook URL has the format:  
     `[Base URL]/webhooks/[trigger id]/[path]`  
     The trigger id is a 32-character code the trigger gets when it is
     created; `live_url` already contains it. It never changes, not even when
     you rename the path. It is not a secret -- the trigger's secret still
     authenticates every request. An imported trigger is a new trigger and gets
     a new id, so give its senders the new `live_url`.
   - Triggers created before URLs carried the trigger id also answer on
     the old `[Base URL]/webhooks/[path]`, shown as `legacy_url`, so senders
     set up with it keep working. Once every sender uses the new URL, stop the
     old one (`POST /api/webhook-triggers/{id}/stop-legacy-url/`); renaming the
     path stops it too. It cannot be turned back on.

Step 3: Send Data to the URL
----------------------------
You can now configure your external service to send an HTTP `POST` request with
a JSON body to your final URL.

Example:

```http
POST https://your-custom-domain.ngrok.app/webhooks/3f6c1a9e0b2d4c8e9a7f5b1d2e3c4a6b/x7k2mQ9vLp3z
Content-Type: application/json

{
  "example": "payload",
  "any": "data your graph expects"
}
```

Inbound Request Authentication
-------------------------------
By default, requests to your webhook URL must be authenticated:

- **Generic webhook triggers** (`WebhookTriggerNode`) require a secret set at
  the trigger level: create a `Secret` (at least 32 characters) and point
  the webhook trigger's `auth_secret_id` at it with `auth_kind: "webhook"`
  via `/api/webhook-triggers/`. Your sending system must then send that
  secret back on every request as an `EPICSTAFF_API_KEY` header. This is
  mandatory -- there is no way to disable auth for a trigger; every trigger
  either has a configured secret or requests to it are rejected with `401`.
  See the Developer Guide's "Webhook Inbound Authentication" section for
  details.
- **Telegram triggers** are always auth-protected automatically, with
  nothing for you to configure -- the secret-token exchange happens entirely
  between this platform and Telegram when the bot's webhook is registered.

Online / Offline
----------------

Every webhook trigger has an Online / Offline switch. Triggers are Online when created,
and every trigger that existed before the switch is Online.

While a trigger is Offline:

- its URL answers `404 Not Found`, on the old one-segment URL too, and no flow starts,
  not even for a request that arrived just before you switched it off;
- an Ngrok trigger's tunnel is closed, so it shows no URL;
- everything else about it is kept: path, trigger id, tunnel settings, secret and allowed
  senders.

Switching it back Online makes it receive requests again at the same URL. One exception:
an Ngrok tunnel without a fixed domain gets a new random address when it opens again
(this is how the free Ngrok plan works), so give your senders the new URL.

Telegram: the bot is not unregistered. While the trigger is Offline, Telegram gets `404`
for each message, and the node's webhook panel says the trigger is offline. Telegram keeps
trying to deliver a message for a limited time, so messages sent while the trigger is
Offline may arrive, and start flows, once it is Online again, or may be lost. Switching it
back Online registers the bot again with Telegram, so changes made while it was Offline (a
new secret or path, a new Ngrok address) take effect. If that registration fails, the
trigger is still switched Online and you see a warning; register the bot again from the
node's webhook panel.

Twilio: while the trigger is Offline, phone calls to every Twilio channel that uses it are
refused, on a direct trigger and on an Ngrok one. The caller hears Twilio's "an application
error has occurred" message and the call ends. Calls are refused from the moment you switch
the trigger Offline; at worst, if the platform misses the change, it takes up to 60 seconds.
A call already in progress is not cut off. Switching the trigger back Online lets calls
through again, at worst within the same 60 seconds. You can still set up a phone number's webhook while the trigger is Offline,
as long as the trigger has a fixed address (a direct trigger, or an Ngrok trigger with a
domain); calls to it start working once the trigger is Online.

A Twilio channel also has its own "Is enabled" switch. It still works and stops calls to
that one channel only; the trigger's switch stops every channel that uses the trigger.

Who may switch it: anyone who may edit the trigger. When a flow's trigger node uses the
trigger, that also needs permission to use flows, as for any other change to the trigger.
Moving a trigger to the recycle bin and restoring it keeps its switch. Flow export and
import keep it too; a file exported before the switch existed imports the trigger Online.

Allowed Senders
---------------

Each webhook trigger can also limit who may send to it. Choose one of two modes:

- **Any sender** (the default, and what every existing trigger keeps): no limit.
- **List of addresses**: only senders inside one of the entries you list, 1 to 50 of
  them. An entry is an IP address (`203.0.113.7`), a range (`203.0.113.0/24`,
  `2001:db8::/32`), or the preset `preset:telegram`, which stands for Telegram's
  published webhook addresses and is kept up to date with EpicStaff releases.
  Entries are saved in a standard form (`203.0.113.7` becomes `203.0.113.7/32`), and
  duplicates are removed. A range that covers every address (`0.0.0.0/0`, `::/0`) is
  refused: choose Any sender instead.

A request from a sender outside the list is refused with `403 Sender not allowed`
and starts no flow. This is checked before the secret, so such a sender gets `403`
even with a wrong secret. The secret is still required for every sender you allow.

There is no "local network only" choice. To accept only senders from your own network,
choose a list and enter your network's range yourself (for example `192.168.10.0/24`),
keeping the limits below in mind.

What the list can and cannot do:

- The sender is the address EpicStaff's web server (nginx) sees. If EpicStaff runs behind
  a load balancer or reverse proxy, the check is only correct when the administrator
  sets `NGINX_REAL_IP_ENABLED=true`, lists that proxy in `NGINX_TRUSTED_PROXIES`, and the
  proxy adds the client's address to `X-Forwarded-For`. Otherwise every sender looks like
  the proxy, and a list refuses everyone.
- Where Docker passes outside requests on through its own proxy (Docker Desktop, rootless
  Docker or Podman, or IPv6 clients when Docker's network is IPv4 only), every outside
  sender arrives from the same Docker gateway address. A list then cannot tell them
  apart: it refuses them all unless you list the gateway address, and listing it lets
  them all in.
- The list limits who may send; it does not replace the secret, and it does not separate
  organizations that share one EpicStaff server.
- A range that covers the server's own Docker networks (often inside `172.16.0.0/12` or
  `192.168.0.0/16`) also lets in EpicStaff's own services, which send from those addresses.
- The list applies to webhook requests only. Calls to a Twilio channel that uses the trigger
  are not checked against it.
