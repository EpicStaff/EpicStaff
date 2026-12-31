# Build a plugin's frontend for EpicStaff's frame

A plugin's page is a single-page app built to static files, in any framework. EpicStaff shows it in a frame on the
plugin's own origin (its host from the deployment's `PLUGINS_HOST_TEMPLATE`, such as `weather-app.example.com`); people
can also open that address directly. This page lists what a page has to do to behave well in both places. The [Weather sample](../../../plugin-samples/weather/spa/) does all of
it in a few hundred lines of plain TypeScript.

## Start the SDK before the router

```ts
const plugin = await startPlugin({ routing: 'pathname' });
const login = createPluginLogin(plugin); // only for a plugin with a backend
startRouter();
await login.start();
```

`startPlugin` removes EpicStaff's `es_org` hint from the address before your router reads it, and from then on keeps
EpicStaff's address in step with your routes ([Frame protocol](../reference/frame-protocol.md#navigation)).

## Use relative paths and the platform config

- Never hard-code your plugin's address or EpicStaff's: the same build runs on every deployment.
- Serve assets with absolute paths (`/app-1a2b.js`), so a deep link such as `/oauth/callback` loads them.
- The platform config at `/.well-known/epicstaff/config.json` tells the page EpicStaff's origin, its own API prefix and
  where to sign in; `startPlugin` loads it.

## History: replace, never push

Inside EpicStaff every navigation of your frame lands in EpicStaff's own history. `startPlugin` turns your router's
`pushState` into `replaceState` plus a message to EpicStaff, which adds the entry to its own address instead. Do not
navigate the frame with links to other documents, `location.assign` or `location.href = …` in a flow the person did
not ask for; use `location.replace` when you must. The SDK's sign-in does.

## Sign in and call your backend

- Show the sign-in states: "Signing in…", "You do not have access to … in this organization" (`access-denied`),
  "Your EpicStaff session has ended" with a "Sign in again" button (`session-ended`, which inside EpicStaff never
  navigates on its own), "… is being updated. It will be back in a few minutes." (`maintenance`), and an error with
  "Try again" (`failed`). See [JS SDK](../reference/js-sdk.md#pluginlogin).
- Call your own API only through `login.fetch('/api/…')`. It adds the person's token, renews it when the gateway asks,
  and never sends it anywhere else.
- Keep the token where the SDK keeps it: in memory. Do not copy it into `localStorage`, `sessionStorage`, cookies or
  URLs.
- `login.session` names the person, the organization and their plugin permissions, for display. Your backend must not
  trust the browser for any of it: it reads the signed [gateway context](../reference/gateway-context.md) instead.
- Public pages of your plugin can render before the sign-in finishes; pages that need the person can wait for
  `login.state === 'signed-in'` (`onChange` tells you).

The person's token works only on your plugin's `/api/` through EpicStaff's gateway. A plugin page cannot use
EpicStaff's own API: EpicStaff refuses every request from a plugin origin except the token exchange.

## While your plugin is being updated

During an upgrade the gateway answers your `/api/` with `503` and `X-EpicStaff-Gateway-Deny: maintenance`: while the
plugin itself is offline, and, once it is back, for the people of each organization until that organization's upgrade
hook has finished. EpicStaff also signs nobody in to the plugin in such an organization, so `login.state` can be
`maintenance` too.

- **Inside EpicStaff** there is nothing to build. `login.fetch` tells EpicStaff (`availability.changed`), and EpicStaff
  shows its own maintenance panel instead of your page, then opens your page again once the plugin is back.
- **On your own address**, show "… is being updated. It will be back in a few minutes." while `login.availability` is
  `maintenance`, and check again every 30 seconds: `renew()` when `login.state` is `maintenance`, then any route behind
  the sign-in through `login.fetch`. Ask such a route, not a public path, which answers as soon as the plugin runs. See
  [Availability](../reference/js-sdk.md#availability).
- When `login.state` is `access-denied`, `session-ended` or `failed`, show that instead, even while `availability` is
  still `maintenance`: an organization whose upgrade failed for good gets no access, and the person needs to see why.
- Pages already loaded keep their state, so reload what they show once `availability` is `available` again: an answer
  that came during the update was a refusal.

The [Weather sample](../../../plugin-samples/weather/spa/src/availability.ts) does exactly this.

## Streaming and WebSockets

A browser cannot set `Authorization` on a WebSocket, so a WebSocket to your `/api/` cannot carry the person's token in
this version. Until it can:

- stream with Server-Sent Events or a streamed `fetch` response through `login.fetch` (the gateway does not buffer
  `/api/` responses), or
- issue your own short-lived, single-use ticket from an authenticated `POST /api/ws-ticket`, and accept the WebSocket
  on a declared [public path](public-paths.md) that checks the ticket. The public path's context has no person: your
  backend links the ticket to the person when it issues it.

## Give your app a menu

Your app does not need a menu of its own inside the frame: list its pages under `spa.navigation` in the manifest, and
EpicStaff draws the list in its own sidebar while the app is open. [App menu](../reference/manifest.md#app-menu) has
every rule.

1. Add an icon file for each page under `icons/`, in your plugin's source next to `manifest.json`: SVG or PNG, at most
   16 KiB, drawn as one still shape on a transparent background. EpicStaff paints it in the colour of the row, so it
   follows the light and dark themes, and the icon's own colours do not show. An SVG may not animate, and its `<use>`
   elements may not copy each other ([Icon](../reference/manifest.md#icon)).
2. List the pages in the manifest, each with a label of at most 32 characters, a path of your routes and its icon. A
   label is plain text: letters of any script, digits, punctuation and single plain spaces, with nothing invisible in
   it, and no two labels may differ only in case:

   ```json
   "spa": {
     "entry": "index.html",
     "navigation": [
       { "label": "Overview", "path": "/", "icon": "icons/overview.svg" },
       { "label": "Projects", "path": "/projects", "icon": "icons/projects.svg" }
     ]
   }
   ```

3. To show an entry only to some people, give it a `permission`: a permission your `user_permissions` declares. Only
   people who hold that permission on your plugin see the entry; here, only those who may change the organization's
   settings (`delete`, given to Org Admins by default):

   ```json
   "spa": {
     "entry": "index.html",
     "navigation": [
       { "label": "Overview", "path": "/", "icon": "icons/overview.svg" },
       { "label": "Settings", "path": "/settings", "icon": "icons/settings.svg", "permission": "delete" }
     ]
   }
   ```

   **Hiding an entry is not access control.** Everyone who may open your app can still reach `/settings` by its path:
   typed, bookmarked or linked. Your plugin must check the permission itself: on your backend, in the gateway
   context's `permissions`, for every request that reads or changes the settings
   ([Give people permissions in your plugin](user-permissions.md#use-them-in-your-plugin)), and on the page, in the
   SDK's `session.permissions`, so that a person without it is told so instead of seeing a broken page.
4. Make your router answer each path. A click on an entry reaches your page as a navigation EpicStaff starts (the
   frame protocol's `nav.navigate`), and the SDK's `startPlugin` moves your router there, as it does for EpicStaff's
   Back and Forward.
5. Keep `startPlugin` running. The entry EpicStaff highlights follows EpicStaff's address, which follows the paths
   your page reports (`nav.changed`). A page that does not speak the frame protocol never reports them, so the
   highlight does not follow its links; it stays on the entry that was clicked.
6. Remove the menu your page drew itself, if it had one.

`epicstaff-store validate` and `pack` check the menu and its icons, and `pack` takes only the icon files the menu
names. A menu change ships like any other change: with a new version ([Local development](local-development.md#ship-a-change)).

## Keep data on your backend

Never keep the only copy of anything in the browser's storage (local storage, IndexedDB, cookies). The browser keeps it
under your plugin's address, and that address belongs to the deployment: when its operator changes EpicStaff's domain
or the plugin host template, the plugin moves to a new address and its browser storage stays behind
([Changing the domain](../operator/enable-plugins.md#changing-the-domain)). Your backend is the source of truth; use
browser storage only for what can be rebuilt from it, such as a cache or a person's last-open tab.

## Theme

Take every colour from the `--es-*` tokens, with defaults in `:root` for the page outside EpicStaff
([Frame protocol](../reference/frame-protocol.md#theme)). The SDK applies EpicStaff's values and follows theme changes.

## Popups for external providers

A provider's sign-in page cannot be framed; open it in a popup with `login.openPopup`, from a click handler. See
[Receive an external provider's callback](external-callbacks.md).

## Develop the page against a development server

While a SuperAdmin has set "Frontend dev server port" on your plugin's Development tab, EpicStaff serves your plugin's
own host from a development server on your machine. The frame's address does not change: the page still runs on
the plugin's own host, so the sign-in, the frame protocol and the platform config work as with the published
page, and the SDK needs no option for it.
[Local development](local-development.md#develop-the-page-against-a-development-server) shows how to start one and
what any development server must allow.

What your page's code has to do for it:

- Load assets by path (`/app.js`), never by the development server's own address (`http://127.0.0.1:5173/app.js`): the
  browser reaches that server only through your plugin's host.
- Connect live reload or hot updates to the page's own origin (`location.host`), not to the development server's host
  and port. The Weather sample's `npm run dev` reloads the page through `/esbuild` on the page's origin.
- Leave `/.well-known/epicstaff/` and `/api/` alone: EpicStaff keeps answering them, with the platform's pages and your
  backend (or the development backend), whatever your development server would serve there.
- A reload inside EpicStaff is a new page: the SDK greets EpicStaff again and signs in silently, so the person stays
  signed in and EpicStaff's address stays in step with your routes.

## Check it

- Inside EpicStaff: open the plugin from the Apps list, move between your routes and your app's menu entries, use EpicStaff's Back and Forward, and
  switch organization (the frame reloads in the new organization).
- On its own: open `https://<plugin host>/<route>` in a new tab; EpicStaff's login or organization chooser
  appears and brings you back to the same route.
- [Local development](local-development.md) shows how to run all of this on your machine.
