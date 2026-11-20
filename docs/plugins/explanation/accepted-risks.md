# Accepted risks

This page lists what the plugin platform does not protect against, so that operators can decide
whether, and which, plugins to install. Each limit is a deliberate choice for this version. See
[the plugin lifecycle](lifecycle.md) for what each step does.

## Installing a plugin means trusting its code

A plugin's backend runs its own Python code on the deployment's plugin node, and its page runs
its own code in people's browsers. EpicStaff limits what that code may reach, but it does not
check what it does. "Trusted" means the package is signed with a key the operator trusts;
"Untrusted" only says it is not. Neither says the code is safe: review a plugin, or trust its
publisher, before approving it.

## A market's first listing is taken as served

EpicStaff refuses an old copy of a market's files by comparing it with what it accepted from the
same source before. The first point of comparison is taken when a SuperAdmin adds the source:
EpicStaff reads the market's `index.json` and `revocations.json` then, checks them with the key
just pinned, and stores their sequences. Whoever controls the market's host at that moment, even
without the market's signing key, can serve an older publication the market signed, and EpicStaff
takes it as its baseline: a version the market has revoked since can then be installed from the
source, as Trusted. The same holds every time a source is removed and added again, which is why
a sync refused with `market_rolled_back` must never be cleared that way.

What limits it:

- **The index expires.** Nothing is installed from an index past its `expires_at`, so an older
  publication is of use only until its index expires: 30 days after it was written by default, at
  most 365.
- **The baseline is taken when the source is added,** not at its first sync. The window is the
  moment of adding, and every later sync must be at least as new as what was accepted then, its
  revocation list at least as new as the one its index names.
- **Installed plugins are not affected.** A plugin installed from a source is bound to that source,
  and a removed source added again is a new source the plugin is not bound to: a listing accepted
  then neither changes nor updates what is installed.

See [Expiry and replay](../reference/market-protocol.md#expiry-and-replay).

## Automatic updates trust the market's key

A SuperAdmin can let a market source update its plugins by itself ([Update
policy](../operator/add-a-market-source.md#update-policy)). EpicStaff then installs a newer
version nobody reviewed, whenever its review shows nothing new: no new access, outbound hosts,
public paths, user permissions, settings, database, backend or signer, no new migrations or
`upgrade` hook, and no change to what EpicStaff shows about the plugin. That version's code is
new. It runs within the access already approved, but it can do anything that access allows, in
every organization the plugin is added to, and its page runs new code in people's browsers,
showing whatever it likes inside the plugin's frame. The only thing vouching for it is the market's signing key:
whoever holds that key can ship code to every deployment that chose automatic updates, without a
person looking at it first.

What limits it:

- **Nothing new is approved by itself.** Any growth in what the plugin asks for, a new signer,
  migrations or an upgrade hook holds the version for a SuperAdmin, and the approval checks
  access growth again before the upgrade starts.
- **EpicStaff's own pages change only after a review.** A change to the app menu in the
  sidebar, the plugin's name, description or publisher, its icon or any menu icon (compared by
  content, not file name), or the texts EpicStaff shows for it (user permission descriptions,
  setting labels, descriptions and allowed values, and the reasons for its access and outbound
  hosts) always waits for a SuperAdmin. Otherwise a market's key could turn a reviewed plugin
  into one that looks like EpicStaff, in EpicStaff's sidebar, role editor or settings form,
  without anyone seeing it ([A plugin chooses what EpicStaff's own sidebar
  shows](#a-plugin-chooses-what-epicstaffs-own-sidebar-shows)).
- **It is a choice per source.** Every source starts with manual updates; switching one to
  automatic asks for confirmation and is recorded in the audit log.
- **The package is checked as for any update:** the size and SHA-256 the signed index lists, and
  a signature with a key pinned for the source. Revoked versions and an expired index install
  nothing.
- **It is undone when it fails.** A failed automatic upgrade is cancelled within about 5 minutes,
  and the previous version runs again, unless a person has taken it over. Choosing such
  releases only, without migrations or an upgrade hook, is what makes that cancel safe.

Keep a source on manual updates when you would not trust its market's key with your plugins'
code.

## Revocations are advisory

When a market revokes a version a plugin runs, EpicStaff warns the SuperAdmins on the plugin's
page and by email, and refuses to install that version or approve a package of it. It does not suspend,
stop or uninstall the plugin: the plugin keeps running in every organization, with its access,
until a SuperAdmin updates, suspends or uninstalls it. A market, or whoever holds its key, can
therefore never switch off a plugin on a deployment; the cost is that a version the market found
dangerous keeps running until someone reads the warning and acts. Without an SMTP relay, the
warning on the plugin's page is the only one ([A revoked version you
run](../operator/add-a-market-source.md#a-revoked-version-you-run)).

## Confirming a market's new key trusts its announcement

When a market [rotates its key](../reference/market-protocol.md#key-rotation), its old key signs a
`market.json` that names the new one, and EpicStaff proposes that key to the SuperAdmins. The
signature proves only that whoever holds the old key wants the new one: if the old key leaked,
the announcement may come from someone else. EpicStaff never trusts a proposed key by itself; a
SuperAdmin confirms it. That confirmation is what trusts the new key, so it rests on the
fingerprint the market's operator gave them through another channel, as for the first key.

What limits it:

- **Nothing is trusted without a person.** A proposed key verifies no file and no package until a
  SuperAdmin confirms its full public key. A source that never confirms keeps its last good
  listing (`market_key_unconfirmed`).
- **Replaying an older `market.json` changes little.** `market.json` has no sequence, so a host can
  serve an earlier one. At most, served with the market's current index, it withdraws a proposal
  nobody has confirmed yet, until the real `market.json` is served again; the proposal then comes
  back without a second email. It cannot make a key trusted, and it cannot strip a confirmed key: a
  key is retired only by a fully accepted sync whose `market.json` is signed by a key pinned after
  it. A retired key is kept and never trusted again, so files it signed earlier, served again,
  are refused as outdated.
- **The first update after a rotation waits for a review.** Its signer changed, so it is held for
  a SuperAdmin even on a source that updates automatically.

## A lost market key means adding the source again

A market whose key is lost or compromised has nothing to endorse a new key with. The only way out
is to remove the source and add it again with the new key. That resets the source's replay
baseline, with the risk described in [A market's first listing is taken as
served](#a-markets-first-listing-is-taken-as-served), and the plugins installed from the old
source stay installed but are bound to it for good: they can no longer be updated from the market,
only deleted permanently and installed again. A re-pinning action that would keep the baseline and
the bindings is not available.

## A private market's read token

A source's read token is stored encrypted with the deployment's secrets key
(`SECRETS_ENCRYPTION_KEY`), like plugin settings, shown only by its last 4 characters, and sent
only to addresses under the source's own address, never through a redirect. Two consequences:

- **Development mode sends it in clear.** In [plugin development
  mode](../how-to/local-development.md) a market may be served over plain `http://`, and the token
  then travels unencrypted. Use a token issued for development there.
- **Dropping an old secrets key loses it.** A token encrypted with a key later removed from
  `SECRETS_ENCRYPTION_PREVIOUS_KEYS` can no longer be read: the source fails with
  `market_access_denied` (`EpicStaff can no longer decrypt this source's read token (the secrets
  key changed); enter it again.`) until a SuperAdmin enters it again.

## Store images are reachable by their hash

The Store's images, a plugin's icon and screenshots, are served by EpicStaff without signing in,
because a browser's `<img>` sends no login. Anyone who knows an image's address, which holds its
SHA-256, can fetch it, signed in or not. The address cannot be guessed. For a public market this
shows nothing the market does not already show. For a [private
market](../reference/market-protocol.md#private-markets) it is the same: EpicStaff downloads its
images with the source's read token, then serves its copies by hash without login, so they are
protected only by their hash being unknown, and every signed-in user of the deployment sees those
hashes in the Store. An image grants nothing, and a private market may leave its images readable
without a token for the same reason.

What limits it: EpicStaff serves only images it downloaded and checked against the signed index
(size, SHA-256, format, and an inert SVG), with the content type it stored, never guessed,
`X-Content-Type-Options: nosniff`, a sandboxing `Content-Security-Policy` and
`Cross-Origin-Resource-Policy: same-origin`.

## Links in market text lead to outside sites

A plugin's description, data disclosure and changelogs are written by the market, and the Store
shows their links, as it shows the plugin's homepage, support, privacy policy and repository
addresses. A link leads wherever the market chose, outside EpicStaff. EpicStaff keeps only
`https://` and `mailto:` links, opens them in a new tab without telling the target where the
person came from (`noopener noreferrer`), and marks them `nofollow ugc`; it never loads an image
from market text ([What the Store shows](../reference/market-protocol.md#what-the-store-shows)).
It does not judge where a link goes: treat it as you would a link in an e-mail from the market's
operator.

## Plugins on one node share a container

Every plugin backend on a node runs in the same container, each as a process of its own under a
Unix user id of its own. They are separated by process and user permissions only, not by
virtual machines or separate containers.

## What co-located plugins can see of each other

A plugin can see the other plugins' processes, the ports they listen on and their identifiers.
It cannot read their files, their environment, their keys or their data, in their directories or
in their databases.

Two things they still share:

- **UNIX sockets in the abstract namespace.** These have no file, so file permissions do not
  apply: a socket one plugin opens there can be reached by every other plugin on the node. Use a
  socket in your own directory instead, or none.
- **The node's ephemeral ports.** Every plugin on the node shares its ephemeral ports, 21000 to
  65535, about 44,500 of them. A plugin cannot `bind()` a socket, TCP or UDP, and its new TCP
  connections are capped and rate-limited. The node stops a plugin, and keeps it stopped until a
  SuperAdmin restarts it, when the plugin's user has a TCP socket listening on any port (a
  `listen()` without `bind()`) or holds more than 1,280 network sockets in all, UDP sockets that
  are connected and never send included. TCP connections it accepted on its own port do not
  count. The node checks once a second, so a plugin can press on the ports for up to a second
  before it is stopped ([Runtime](../reference/runtime.md#how-the-backend-is-started)).

## A plugin chooses what EpicStaff's own sidebar shows

While an app is open, EpicStaff's own sidebar shows the app's name, its icon and its menu (`spa.navigation`): labels
and icons the plugin chose, outside the plugin's frame. A label such as "Change password" looks like part of
EpicStaff, although it opens a page of the plugin.

Showing the menu under the app's name and switcher does not protect anyone by itself, because the plugin chooses its
name and icon too. A plugin named "EpicStaff", with an icon like EpicStaff's logo and labels such as "Settings" and
"Change password", can make the whole sidebar look like EpicStaff's own.

What protects people is the SuperAdmin's review. The review of every install and upgrade shows the plugin's name, its
icon and its menu (every entry's icon, label, path and permission, whoever the entry is shown to), and an upgrade that
changes the menu says so. Read them before approving,
and refuse a plugin that looks like EpicStaff or like another app. An upgrade's review also says when the name, the
description, the publisher or a text EpicStaff shows for the plugin changes, and which icons are redrawn or new,
compared by content, so an icon redrawn under the same file name is pointed out too. A market source that updates
plugins automatically never installs such a version without this review
([Automatic updates trust the market's key](#automatic-updates-trust-the-markets-key)).

The rules make sure that what the review shows is what people see:

- A label is at most 32 characters of text that shows all it holds: no invisible character (format or default-ignorable
  characters, such as bidirectional overrides, zero-width spaces and fillers), no whitespace but the plain space,
  none at either end, and at least one visible character. So a label cannot reverse, hide or blank out part of its
  text. Two labels of a menu cannot differ only in case or in a look-alike form, such as fullwidth letters, and a
  menu has at most 12 entries.
- Icons pass the same safety checks as the plugin's icon, and menu icons are drawn as one-colour shapes. No icon can
  animate: SMIL animation, CSS animations and transitions are refused, so an icon cannot change while people look at
  it. An icon's file changes only with a new version, whose review shows it.

EpicStaff does not judge what a name or a label says or what an icon shows. An SVG icon can also draw differently
in different places, as its file allows: a CSS media query or a `<switch>` element picks what to draw by the size the
icon is drawn at, the theme or the browser's language, so the review can show a different picture than a member's
sidebar. When that matters, read the icon's SVG source before approving.

An SVG icon can also be built to draw slowly. The checks cap `<use>` elements and refuse chains of them, but not the
other elements that make a browser do much work for a small file: a `<pattern>` tiled across the icon, a `<filter>`
(blurs, lighting, turbulence), or an `<feImage>` that draws another part of the same file. Such an icon slows down
every page that draws it: the Apps list, EpicStaff's sidebar while the app is open, and the review itself. This holds
for the plugin's icon and its menu icons alike. The planned fix is an allow-list of SVG elements and attributes for
both, so that only plain shapes, paths and fills pass. Until then, refuse a plugin whose icons are slow to draw in the
review.

## Keeping organizations apart inside a plugin is the plugin's job

EpicStaff keeps each organization's data apart in EpicStaff, and gives a plugin a key per
organization. Inside the plugin's own backend and database, one process serves every
organization it is granted to: keeping their data apart there is up to the plugin's code.

## Declared access covers every item of a type

A plugin's `access` grants actions on a type of resource, such as `flows: read`, across the whole
organization it is granted to. It is not limited to the items the plugin created, except for the
secrets it may refer to.

## Organizations' admins add plugins themselves

An Org Admin, or a custom role that may edit the organization, can add any installed, running
plugin to their organization from the Store without asking a SuperAdmin ([Add plugins to an
organization](../operator/organization-plugins.md)). The SuperAdmin's review of the package is
what vouches for the plugin; the SuperAdmin does not choose which organizations get it. No
setting keeps a plugin for SuperAdmins to add.

What limits it:

- **The access ceiling.** An admin adds a plugin, or adds it back, only when their own role in
  the organization holds every action the plugin declares, so adding a plugin never hands its
  backend more than the admin could do themselves. The built-in Org Admin holds every action a
  plugin can declare, so the ceiling binds a custom role with `organizations.update` that lacks
  some access the plugin declares; a SuperAdmin, or an Org Admin, adds such a plugin
  ([The access ceiling](../operator/organization-plugins.md#the-access-ceiling)).
- **For an Org Admin, the SuperAdmin's review is the only check.** Since the built-in Org Admin
  passes the ceiling for every plugin, an Org Admin can add any plugin the SuperAdmin approved,
  with everything it declares.
- **A SuperAdmin's suspension holds.** The organization's admins cannot resume a plugin a
  SuperAdmin suspended there, whether the SuperAdmin did it in the Grants table or by removing it
  from the Store.
- **It is recorded.** Every add, removal and add back is plugin activity, with who did it, and is
  in the audit log.

Suspending is the only SuperAdmin decision about an organization that its admins cannot undo
(uninstalling the plugin suspends it everywhere, and only reinstalling lifts that). After a
SuperAdmin's "Delete data…" the grant is gone once the data is deleted, so nothing remembers the
decision: an Org Admin can add the plugin to the organization again, as new. To keep a plugin out
of an organization, suspend it there and leave it suspended. Its data is then deleted when the
grace period ends, and from that moment the organization's admins can add it again too.

The ceiling is checked when the plugin is added or added back, not afterwards: the plugin keeps
its access when the admin's role later shrinks, or when the admin leaves. And a new version that
declares more access reaches every organization that has the plugin once a SuperAdmin approves
it, whoever added the plugin there.

## A plugin request shows who asked

A member's request for a plugin emails their organization's admins with the requester's email
address. The admins can already see the organization's members, so this tells them nothing new
about the person, but the requester's address does go out by email.

The email also shows the requester's display name, which they chose themselves and EpicStaff does
not check: anyone can call themselves "IT Support". The email says so next to it ("chosen by the
requester, not checked"), cuts it to 64 characters, and names the requester everywhere else, the
subject included, by their email address. Trust the address, not the name.

Other limits:

- **Two members asking at once can both email.** The admins are emailed at most once a day per
  plugin in the organization, but two members who request the same plugin at the same moment can
  each pass that check before the other is recorded, so the admins get the email twice. One
  person cannot do this: their own requests are counted one at a time.
- **Delivered means accepted by the relay.** A request counts as sent once the SMTP relay accepts
  at least one of its emails. A relay that accepts a message and drops it later is not noticed,
  and the once-a-day rule then holds back the next member's email until the day is over.
- **A request can be recorded without anyone being told.** If a member's request is recorded while
  another member's email about the same plugin is still being sent, and that email then fails,
  the first request ends with `notified: false` and nobody is emailed about it. The member sees
  that the admins were already told today, which is then not true. The window is the time one
  email takes to send.

## "On behalf of" is the plugin's statement

When a backend calls EpicStaff on behalf of a person, EpicStaff checks that the person is a member
who may use the plugin in the organization. It does not check that the person asked for the call.

## Outbound access

A backend reaches only the hosts its manifest declares, over HTTPS on port 443. A change to that
list takes effect within about 30 seconds. A declared host that serves many sites behind one
name lets the plugin reach all of them.

## Code runs in the sandbox outside the outbound hosts

A plugin whose access includes `create`, `update` or `use` on flows, or `create` or `update` on
tools, can have code of its choosing run in EpicStaff's sandbox: by writing a flow or a tool that
holds code, or by running a flow. The sandbox has its own network access, and the plugin's
outbound hosts do not apply to that code. So the list a SuperAdmin approves bounds the plugin's
backend, not what its flows and tools can reach. A flow a plugin writes also runs, with its code,
whenever someone in the organization runs it, even when the plugin may not run flows itself. A
tool's code runs whenever an agent calls the tool. The review warns about this
([review warnings](../reference/manifest.md#review-warnings)). Grant `flows` `create`, `update`
or `use`, or `tools` `create` or `update`, only to a plugin you would trust with that network
access.

Tools `create` or `update` has a second effect: the plugin can point an agent at an MCP server
that is not one of its outbound hosts. The agent, not the plugin's backend, connects to it, so
the outbound hosts do not apply there either.

## Soft limits

Some limits are enforced after the fact. A process may briefly use more memory than its cap
before it is stopped, and the database statement timeout is a setting of the plugin's role that
the node puts back when it was changed, rather than a hard limit.

## What a suspension does not stop

A suspension stops runs, keys and people's access at once, but not everything: AI features
outside runs, resources a running step reaches by name, voice conversations already open, and
the plugin's own database and outbound access, which belong to the plugin, not to one
organization. A run that starts in the moment a suspension is being saved may keep running for
up to about a minute before it is stopped. The full list is in
[the plugin lifecycle](lifecycle.md#what-a-suspension-does-not-stop).

## Deleting data

When an organization's plugin data is deleted, EpicStaff deletes everything the plugin created in
EpicStaff, but the plugin deletes its own data. Its organization removed hook can fail, or a
SuperAdmin can skip it: that data then stays where the plugin keeps it until the plugin itself is
deleted. Deleting a plugin deletes its database and its upgrade backups; back up the database volume
first if the data may be needed. Plugin activity is kept after its plugin and its organizations
are gone.

What a plugin created stays the plugin's, even after people in the organization edited it, and
a file a person overwrote under the plugin's name stays the plugin's file. Deleting the plugin's
data in the organization deletes them all, people's edits included: EpicStaff does not hand a
resource over to the organization when someone changes it. Copy what should outlive the plugin.

## Backups hold every organization's data

Before an upgrade runs migrations, the plugin node backs up the plugin's whole database: every
organization's data in it, organizations whose data was deleted since included. That data stays
in the backups until they are deleted: at most the grace period, and only the three latest
upgrades' backups are kept. Backups are deleted with the plugin. They are not encrypted on the
node; the volume and a directory only the node agent can open are the boundary. Copy them off
the host only as carefully as the database itself.

## No automatic rollback, no downgrade

EpicStaff never rolls an upgrade back by itself, and never installs an older version over a
newer one. A failed upgrade waits for a SuperAdmin: retry it, approve a newer version, cancel it
while the database holds no change of the new version, or restore the backup the upgrade took. A
restore loses every change made to the database since that backup. The one exception is an
upgrade EpicStaff started by itself on a source with automatic updates: when it fails, EpicStaff
cancels it, unless a person has taken it over by retrying it, replacing it or restoring
its backup ([Update
policy](../operator/add-a-market-source.md#update-policy)).

## Cancel trusts the plugin's own migration ledger

Whether an upgrade can still be cancelled is decided from the migration ledger in the plugin's
database. The plugin's migrations can write to that table, so a plugin can make EpicStaff think
its database holds no change of the new version when it does. Cancelling then starts the old
version on that database.
