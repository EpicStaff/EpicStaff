# SSL (HTTPS) for nginx

nginx serves plain HTTP on port 80 unless `NGINX_SSL_MODE="on"` in `src/.env`. With
SSL on, nginx includes the HTTPS server block (`src/nginx/templates/ssl-on.snippet.template`),
which reads the certificate and key from `/etc/nginx/certs/` — mounted read-only from
`src/nginx/certs/` in `src/docker-compose.yaml`:

```
src/nginx/certs/fullchain.pem   # certificate
src/nginx/certs/privkey.pem     # private key
```

For a public deployment, put a CA-issued certificate there (e.g. from Let's Encrypt).

## Self-signed certificate for local testing

Run from the repo root, replacing `example.com` with your `NGINX_SERVER_NAME`. It needs
only Docker — `openssl` runs inside a throwaway Alpine container.

Bash / Git Bash:

```bash
docker run --rm -v "$(pwd)/src/nginx/certs:/certs" -w /certs alpine \
  sh -c "apk add openssl && openssl req -x509 -nodes -days 365 -newkey rsa:2048 -keyout privkey.pem -out fullchain.pem -subj '/CN=example.com'"
```

PowerShell:

```powershell
docker run --rm -v "${PWD}/src/nginx/certs:/certs" -w /certs alpine `
  sh -c "apk add openssl && openssl req -x509 -nodes -days 365 -newkey rsa:2048 -keyout privkey.pem -out fullchain.pem -subj '/CN=example.com'"
```

Then set `NGINX_SSL_MODE="on"` in `src/.env` and recreate nginx so it picks up the
new value (`restart` does not re-read `.env`):

```bash
cd src
docker compose -f docker-compose.yaml --env-file ./.env up -d epicstaff-nginx
```

Browsers will warn about the self-signed certificate; that is expected.

Note that `src/.env.example` ships with `NGINX_SSL_MODE=on` (production default),
while `python scripts/envtool.py --dev` renders `off`. With `on` and no certificate, nginx
doesn't start: its log (`docker logs epicstaff-nginx`) names the missing file. Add the
certificate as above, or set `NGINX_SSL_MODE=off` only if a load balancer in front of nginx
handles TLS (see below).

Webhook triggers and Twilio calls reach nginx on `WEBHOOK_PUBLIC_BASE_URL` like every other
request, so `NGINX_SSL_MODE` applies to them too; nginx has no separate listener for them. Of
EpicStaff's routes, only `/webhooks/` and `/voice/` need to be reachable from outside (see
`docs/webhook/Webhook_Developer_Guide.md`). A tunnel or reverse proxy of your own that serves
them must forward only those two paths: forwarding the whole site to nginx makes the login,
the API and the admin of every organization public.

## HSTS

`NGINX_HSTS_ENABLED` decides whether nginx sends `Strict-Transport-Security:
max-age=31536000; includeSubDomains`. It doesn't depend on `NGINX_SSL_MODE`. It has no
production default, so `src/.env` must set it:

- `true` for any deployment users reach over HTTPS.
- `false` if any subdomain of your domain is served only over plain HTTP. With `true`,
  browsers refuse to open such a subdomain for a year.
- `false` for a VPN-only instance with an internal certificate. With `true`, an expired or
  mismatched certificate blocks the site in browsers, with no way to click through, until
  it is replaced.

## Behind a load balancer

If a load balancer in front of nginx handles TLS, set `NGINX_SSL_MODE=off`. That turns off
only TLS in nginx and its http→https redirect, which would loop behind a load balancer. HSTS
still follows `NGINX_HSTS_ENABLED`, so set it to `true` and make sure the load balancer
passes the `Strict-Transport-Security` header through to the browser.

nginx then receives plain HTTP. It takes two things from the load balancer's headers, and
believes them only on requests from the addresses in `NGINX_TRUSTED_PROXIES`:

- the browser's scheme, from `X-Forwarded-Proto`, which it passes on to Django;
- the client's address, from `X-Forwarded-For` ([Real client addresses](#real-client-addresses)).

On the EpicStaff side, listing your load balancer there is the only step:

```
NGINX_TRUSTED_PROXIES=192.0.2.10                # one load balancer
NGINX_TRUSTED_PROXIES=192.0.2.10, 192.0.2.11    # several
NGINX_TRUSTED_PROXIES=192.0.2.0/28              # a range of them
```

If you leave it at `none`, Django is told every request came over plain HTTP, and the absolute
links it builds start with `http://`, such as avatar URLs and the flow assistant's stream URL.
The stream URL is then an `http://` link on an HTTPS page: browsers block it as mixed content,
and the assistant's answers never arrive. Every visitor also has the load balancer's address, so
one client, without an account, can use up the login, token refresh and password reset limits
for everybody.

- **List the address nginx sees the load balancer connect from.** That is not always the load
  balancer's public address. To find it, open the site through the load balancer and read the
  first field of the latest lines of `docker logs epicstaff-nginx`. Where Docker relays the
  published port through its own proxy (Docker Desktop, for one), that field is a Docker
  address, such as the network's gateway `172.18.0.1`, for every client. That address can also
  change when the containers are recreated; a load balancer on the same Docker network as nginx
  connects from an address of its own instead.
- **If you list a Docker address, only the load balancer may reach nginx's published ports.**
  Block everything else with a firewall. Every client that reaches the ports directly comes from
  that Docker address too. It can then claim HTTPS and choose its own address in
  `X-Forwarded-For`, which gets it past Django's throttles, the chat limits, the plugin hosts'
  public-path limits and a webhook trigger's list of senders. This applies to everyone who lists
  a Docker address.
- **List exact proxy addresses, not broad ranges.** Any address you list can tell Django a
  request came over HTTPS and choose the client address nginx passes on, the sender of a webhook
  or voice call too. If a listed range is wider than your proxies (a whole Docker subnet, or a
  CIDR that also holds clients), a client inside that range can put any address in
  `X-Forwarded-For`. So can a client that reaches nginx directly from a listed address.
- **The load balancer must set `X-Forwarded-Proto` itself, to `http` or `https`, on every
  request and every listener it has.** Deleting the client's `X-Forwarded-Proto` is not enough.
  nginx accepts header names with underscores, and it reads `X_Forwarded_Proto` and
  `X-Forwarded_Proto` as the same header. A load balancer that only strips `X-Forwarded-Proto`
  by name passes a client's `X_Forwarded_Proto: https` on, and nginx believes it. When the load
  balancer sets the header itself, a client's underscore spelling only adds a second value. Two
  values, or any value other than `http` or `https`, count as not set, and nginx sends its own
  scheme, `http`.
- **Every listed proxy must append the address it received the request from to
  `X-Forwarded-For`** on every request. A proxy that passes the header on unchanged lets every
  client choose its own address.
- **Only IPv4 addresses and CIDRs are accepted**, separated by commas. nginx stops at startup
  on any other value, and its log (`docker logs epicstaff-nginx`) says why. It also refuses a
  `/0` range, which is every client, and a CIDR with host bits set, such as `192.0.2.5/24`.
  Write `192.0.2.5` for that one address, or `192.0.2.0/24` for the whole range. With plugins
  on, it also refuses an entry that overlaps `PLUGINS_NETWORK_SUBNET`: a plugin backend could
  then send nginx any client address.

### Real client addresses

Without a listed load balancer, nginx sees the load balancer's address on every request.
Django's throttles, the chat service's rate limits and the plugin hosts' public-path limits then
count all visitors as one client, so one busy visitor can use up the limit for everyone.

With the load balancer listed in `NGINX_TRUSTED_PROXIES`, nginx takes the client's address from
`X-Forwarded-For` on requests that come from those addresses, and passes it on to every service.
There is no separate switch. nginx reads the header from the right and takes the first address
that is not one of the listed proxies; when every address in it is listed, it takes the leftmost
one, which the client wrote. With one load balancer, that is the address it appended.

- **A chain of proxies** (for example a CDN, then a load balancer) works when every proxy in the
  chain is listed and each appends the address it received the request from. A proxy in the
  chain that is not listed is taken as the client: every visitor then has its address.
- **Set `DJANGO_NUM_PROXIES=1`.** nginx appends the client address it took to
  `X-Forwarded-For`, so the last entry Django sees is the client's.
- Requests that nginx sees coming from any other address keep that address, whatever
  `X-Forwarded-For` they send.
- Trust for `X-Forwarded-Proto` still follows the address the connection comes from, not the
  client address nginx takes from the header.
- **Webhook triggers limited to a list of senders** are checked against the same address. With
  the load balancer listed, that is the real sender. Without it, every webhook and voice call
  through the load balancer has the load balancer's address as its sender, so such a trigger
  refuses them all (or, if its list holds that address, accepts them all).
- **A tunnel or proxy of your own for webhooks** is such a load balancer: list it in
  `NGINX_TRUSTED_PROXIES` and make it append the client's address to `X-Forwarded-For`.
  Otherwise a trigger's allowed senders see only the tunnel's address, and that address must
  never be added to them: it would let in every internet caller. Only the tunnel may reach
  nginx's published ports.

Recreate nginx after changing `NGINX_TRUSTED_PROXIES` (`restart` does not re-read `.env`):

```bash
cd src
docker compose -f docker-compose.yaml --env-file ./.env up -d epicstaff-nginx
```

## Without a load balancer

If nothing sits in front of nginx, keep `NGINX_TRUSTED_PROXIES=none`, the default in both
`src/.env.example` and `python scripts/envtool.py --dev`. nginx then always sends Django its own
scheme, `https` with `NGINX_SSL_MODE=on`, whatever a client claims in its own
`X-Forwarded-Proto`.

## Upgrading

`NGINX_TRUSTED_PROXIES` is new, and `docker compose` refuses to start until `src/.env` has it.
`make env-update` adds it with its default, `none`. That is exactly how nginx behaved before the
variable existed: it always sent its own scheme. An existing deployment therefore keeps today's
behaviour and needs no other change. If a load balancer that ends TLS sits in front of nginx,
replace `none` with its addresses, as [described above](#behind-a-load-balancer), so Django is
told the browser's `https`.

Earlier releases had a separate switch, `NGINX_REAL_IP_ENABLED`, for taking client addresses
from `X-Forwarded-For`. It is no longer read, and you can delete it from `src/.env`: client
addresses now follow `NGINX_TRUSTED_PROXIES` alone. An install that already lists a proxy there
also takes client addresses from that proxy's `X-Forwarded-For` after upgrading, even if the
switch was `false`.

**nginx does not start after the upgrade if:**

- with plugins on, an entry of `NGINX_TRUSTED_PROXIES` overlaps `PLUGINS_NETWORK_SUBNET`;
- a file of your own under `/etc/nginx/conf.d/` sets `real_ip_header` or `real_ip_recursive`
  while `NGINX_TRUSTED_PROXIES` lists a proxy: the directive is then set twice.

Before you upgrade an install that lists a proxy, check:

- Every listed proxy appends the address it received the request from to `X-Forwarded-For`. A
  proxy that only sets `X-Forwarded-Proto` and passes `X-Forwarded-For` on unchanged lets every
  client choose its own address, which gets it past the login, token refresh and password reset
  limits.
- The list holds exact proxy addresses, not broad ranges, and only the load balancer can reach
  nginx's published ports if you listed a Docker address
  ([list above](#behind-a-load-balancer)).
- If you added your own file with `set_real_ip_from` under `/etc/nginx/conf.d/` (the earlier
  plugin docs said to), delete it. Its entries would otherwise add to the trusted proxies
  without the check against `PLUGINS_NETWORK_SUBNET`.
- If a webhook trigger's allowed senders hold your load balancer's or tunnel's address, replace
  it with the real senders' addresses. After the upgrade the sender is the client, so that entry
  matches nobody and the trigger refuses every webhook and voice call.
- If you set `DJANGO_NUM_PROXIES=2` (the earlier advice for a load balancer), set it back to `1`.
  With `2`, a caller that reaches nginx directly can choose its own throttle identity, also for
  the login throttles.
