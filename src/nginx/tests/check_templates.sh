#!/usr/bin/env bash
# Renders src/nginx/templates the way the epicstaff-nginx container does at start-up (its
# docker-entrypoint.d scripts, then envsubst), with the nginx image pinned in
# src/docker-compose.yaml, and runs `nginx -T` (test the configuration and print it) on the result:
#
#   - that it runs what the stack runs: every hook in src/nginx/docker-entrypoint.d, which
#     src/docker-compose.yaml and the labs in tests/gateway and tests/development must mount too,
#     and every variable src/docker-compose.yaml passes to epicstaff-nginx, which this script and
#     each lab's nginx must set; and that the hooks refuse what they must: TLS on without a
#     certificate, an NGINX_HSTS_ENABLED that is not a boolean, and an NGINX_TRUSTED_PROXIES that
#     is not none or a list of IPv4 addresses and CIDRs, or that holds an empty entry, a /0 range
#     or a CIDR with host bits set, an NGINX_REAL_IP_ENABLED that is not a boolean, or is true with
#     nobody trusted or (plugins on) a trusted entry overlapping PLUGINS_NETWORK_SUBNET, a
#     DJANGO_SGI_WORKERS or DJANGO_PORT that is not a whole number in range, and a
#     DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE that is not a byte size greater than 0, which the
#     import-job routes' body cap is rendered from in bytes;
#   - that Django's upstreams are least_conn (requests) and round-robin (websockets, the session
#     event stream) over django_app's servers, DJANGO_SGI_WORKERS of them on their own ports
#     from DJANGO_PORT + 1 up, none of which nginx ever marks failed (max_fails=0) or keeps an
#     idle connection to (keepalive 0);
#   - that every X-Forwarded-Proto a template sets is $forwarded_proto, never the client's header,
#     and never $scheme but on the plugin listeners, which no proxy is in front of; that every
#     location that proxies and passes the client's headers on sends one, so none passes the
#     client's own on; that NGINX_TRUSTED_PROXIES renders the trusted entries, or none; and that
#     NGINX_REAL_IP_ENABLED renders one set_real_ip_from per trusted entry, or no real-IP directive;
#   - every combination of CHAT_ENABLED, PLUGINS_ENABLED and NGINX_SSL_MODE, with throwaway
#     self-signed certificates, and every pair of NGINX_SSL_MODE and NGINX_HSTS_ENABLED among
#     them; with the plugins flag off nothing plugin-related may be rendered;
#   - in each, that Strict-Transport-Security follows NGINX_HSTS_ENABLED alone, whatever
#     NGINX_SSL_MODE: every location of EpicStaff's own server and of the plugin hosts' sends it
#     with the flag true, none with it false;
#   - with plugins on, PLUGINS_DEV_MODE false and true: off, no page decision, no development
#     server location and nothing on 8082; on, both SPA locations ask the page decision, the
#     development server's location hides its cookies, framing rule and policy, asks for
#     localhost and the server's port, and gets no login, key or context, and the development API
#     listener refuses the plugins subnet;
#   - in each, that every location of EpicStaff's own server that proxies anywhere but Django
#     drops the Cookie header and the upstream's Set-Cookie and Clear-Site-Data, and that nginx's
#     X-Frame-Options is the only one (read from the rendered configuration, includes expanded);
#     and that every location of the plugin hosts that proxies, to Django too, does the same;
#   - in each, the webhook tunnel listener, on the port the webhook service's ngrok tunnels forward
#     to (its NGROK_TARGET_PORT default) and never published by src/docker-compose.yaml: plain
#     http whatever NGINX_SSL_MODE, only /webhooks/ and /voice/ (with EpicStaff's cookie rule) and a
#     404 for everything else, and the plugins subnet refused with plugins on; live, that it serves
#     those two to their upstreams, 404s every other route of EpicStaff's server without reaching
#     an upstream, refuses a plugins-subnet caller, and with TLS on answers http without a redirect;
#   - the values 16-normalize-plugins-enabled.envsh derives, and the ones it must refuse, among
#     them the PLUGINS_HOST_TEMPLATE cases django_app and envtool share
#     (src/shared/plugin_host_template_cases.txt); the plugin hosts' and the closing server's
#     server_name for a nested, a flat and a prefixed template; and, live, which server answers
#     a plugin host, an unknown name under the template's parent (closed, 444), EpicStaff's own
#     host and an NGINX_SERVER_NAME alias under that parent, the parent itself and an IP address;
#   - the maintenance answers: the flag test in both SPA locations and the page's named location
#     with its headers, the gateway's maintenance refusal (its map entries and JSON), no
#     open_file_cache (the flag must count from the next request on), and that the committed
#     maintenance page is static (no script, nothing loaded);
#   - that only the /api/ of the internal and development API listeners sets
#     X-Plugin-Network-Secret (from PLUGINS_GATEWAY_SECRET, never from the caller),
#     X-EpicStaff-On-Behalf-Of and X-Plugin-Development-Listener (from a value each listener sets
#     itself: none on 8081, 1 on 8082), that every other location that passes a caller's headers
#     on to Django blanks all three in every spelling, and that the internal checks nginx makes
#     before an upload, a plugin request or a plugin page apply no body limit;
#   - the development mode values the start script must refuse: a non-boolean, an unset one, a
#     template or EpicStaff host that is not a .localhost name, and no PLUGINS_DEV_LOOPBACK_ONLY
#     (the stack was started without src/docker-compose.plugins-dev.yaml, which alone sets it);
#   - live, inside the container: which upstreams receive the browser's cookies and may set
#     one, the package upload route (with a 1 MiB and a 300 MiB package limit), the login callback
#     pages a plugin host serves from src/nginx/plugin-platform, which listener answers a caller
#     on the plugins subnet (127.0.0.0/8 stands in for it) and which refuses it, the headers
#     the internal API listener sends Django, and, with plugins off and on, the health server on
#     127.0.0.1:8081 that the stack's healthcheck asks, next to the internal API listener on the
#     container's other addresses; the X-Forwarded-Proto every upstream is told: a trusted
#     proxy's http or https (also with NGINX_REAL_IP_ENABLED on), and otherwise nginx's own scheme,
#     whatever the client claims; and, with NGINX_REAL_IP_ENABLED on, that the client address is
#     the last X-Forwarded-For entry from a trusted proxy only, and that an address in it never
#     makes a caller one of the plugins network;
#   - a webhook's sender, the X-Real-IP of the tunnel routes: rendered, the http level's real-IP
#     lines follow NGINX_REAL_IP_ENABLED and the tunnel listener's server level has its own, which
#     never inherit them; live, on EpicStaff's server the address every other route is told (the
#     connection's, or with NGINX_REAL_IP_ENABLED on and from a proxy in NGINX_TRUSTED_PROXIES the
#     last X-Forwarded-For entry), on the tunnel listener the rightmost X-Forwarded-For address
#     outside webhook-network in both switch positions, never another network nginx is on nor the
#     plugins network, and never a caller's own X-Real-IP;
#   - webhook-network: in src/docker-compose.yaml, internal and joined by nginx and the webhook
#     service only, nginx's name there (webhook-proxy) on no other network and the one the webhook
#     service's NGROK_TARGET_HOST default, its WEBHOOK_TRUSTED_PROXY_HOST (src/docker-compose.yaml)
#     and 18-check-trusted-proxies.envsh use, the webhook service's name there the one nginx proxies
#     to; live, the tunnel listener listens on nginx's address there alone, so a caller on another
#     network cannot reach it, and without the name it trusts nobody and says so at start-up; and
#     nginx's requests to the webhook service come from that address, the one the name resolves to.
#
# Needs Docker and openssl. The containers publish no ports and have no network, but for the
# tunnel listener's sender checks, which attach them to internal networks of their own (no way
# out); nothing is left behind. Usage, from anywhere: bash src/nginx/tests/check_templates.sh
set -euo pipefail

nginx_dir=$(cd "$(dirname "$0")/.." && pwd)
compose_file="$nginx_dir/../docker-compose.yaml"
hooks_dir="$nginx_dir/docker-entrypoint.d"
gateway_lab_compose_file="$nginx_dir/tests/gateway/compose.yaml"
development_lab_compose_file="$nginx_dir/tests/development/compose.yaml"
platform_dir="$nginx_dir/plugin-platform"
webhook_settings="$nginx_dir/../webhook/app/core/settings.py"

# The port of nginx's webhook tunnel listener: the webhook service's default NGROK_TARGET_PORT,
# which every ngrok tunnel forwards to. Read from there, so the two cannot disagree.
tunnel_port=$(sed -n 's/^.*env\.int("NGROK_TARGET_PORT", \([0-9][0-9]*\)).*$/\1/p' "$webhook_settings")
if [ -z "$tunnel_port" ]; then
  echo "ERROR: no NGROK_TARGET_PORT default found in $webhook_settings" >&2
  exit 2
fi
# nginx's name on webhook-network, the host of that default target (NGROK_TARGET_HOST). The checks
# below hold src/docker-compose.yaml and 18-check-trusted-proxies.envsh to it.
tunnel_alias=$(sed -n 's/^.*env\.str("NGROK_TARGET_HOST", "\([^"]*\)").*$/\1/p' "$webhook_settings")
if [ -z "$tunnel_alias" ]; then
  echo "ERROR: no NGROK_TARGET_HOST default found in $webhook_settings" >&2
  exit 2
fi

# The stack's start-up hooks, by file name. Each container here mounts all of them, and the
# image's entrypoint runs them in the order of their names, as in the stack.
hooks=()
for hook_path in "$hooks_dir"/*; do
  hooks+=("${hook_path##*/}")
done

image=$(awk '/^  epicstaff-nginx:$/ { in_service = 1; next }
             in_service && /^    image:/ { print $2; exit }' "$compose_file")
if [ -z "$image" ]; then
  echo "ERROR: no image found for the epicstaff-nginx service in $compose_file" >&2
  exit 2
fi

work_dir=$(mktemp -d)
live_container=""
client_containers=()
tunnel_network=""
other_network=""
cleanup() {
  local container network
  for container in "$live_container" "${client_containers[@]}"; do
    if [ -n "$container" ]; then
      docker rm -f "$container" > /dev/null 2>&1 || true
    fi
  done
  for network in "$tunnel_network" "$other_network"; do
    if [ -n "$network" ]; then
      docker network rm "$network" > /dev/null 2>&1 || true
    fi
  done
  rm -rf "$work_dir"
}
trap cleanup EXIT
mkdir "$work_dir/certs"

make_certificate() { # $1 = file name prefix, $2 = common name
  openssl req -x509 -nodes -newkey rsa:2048 -days 1 -subj "/CN=$2" \
    -keyout "$work_dir/certs/${1}privkey.pem" -out "$work_dir/certs/${1}fullchain.pem" \
    > /dev/null 2>&1
}
make_certificate "" epicstaff.test
make_certificate plugins- "*.plugins.epicstaff.test"

# What src/docker-compose.plugins-dev.yaml adds to epicstaff-nginx's environment. Development mode
# needs it: src/docker-compose.yaml never sets it, so set_docker_arguments leaves it out.
loopback_marker=PLUGINS_DEV_LOOPBACK_ONLY=true

# A value of the shape `openssl rand -hex 32` gives; the rendered check location must carry it.
gateway_secret=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
# Same shape; the avatar location's secure_link_md5 hashes it into every avatar URL signature.
avatar_signing_secret=fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210

# The policy of the two login callback pages, next to the plugin hosts' frame-ancestors.
platform_page_policy="default-src 'none'; script-src 'self'; base-uri 'none'; form-action 'none'"
# The maintenance page's: no script at all, only its own inline style.
maintenance_page_policy="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
maintenance_body='{"status_code":503,"code":"plugin_maintenance","message":"The plugin is being updated. Try again in a few minutes."}'

failures=0
pass() { echo "ok - $1"; }
fail() {
  echo "not ok - $1"
  failures=$((failures + 1))
}

# The stack's nginx environment: every variable src/docker-compose.yaml passes to epicstaff-nginx
# (a check below fails when one is missing here), with this script's values.
stack_environment=(
  NGINX_SERVER_NAME=epicstaff.test NGINX_SSL_MODE=off NGINX_HSTS_ENABLED=true NGINX_TRUSTED_PROXIES=none
  NGINX_REAL_IP_ENABLED=false DJANGO_HOST=django DJANGO_PORT=8000 DJANGO_SGI_WORKERS=1 FRONTEND_HOST=frontend FRONTEND_PORT=80
  REALTIME_HOST=realtime REALTIME_PORT=8050 WEBHOOK_HOST=webhook WEBHOOK_PORT=8009
  AUDITOR_HOST=auditor AUDITOR_PORT=8010 CHAT_ENABLED=false CHAT_UPSTREAM_URL=http://chat:8200
  PLUGINS_ENABLED=false PLUGINS_DEV_MODE=false "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.test"
  PLUGINS_MAX_PACKAGE_MB=300 PLUGINS_MAX_REQUEST_BODY_MB=20 PLUGINS_GATEWAY_SECRET="$gateway_secret"
  DJANGO_FRONTEND_BASE_URL=https://epicstaff.test PLUGINS_NETWORK_SUBNET=10.235.0.0/24
  STORAGE_HOST=storage STORAGE_PORT=9000 STORAGE_BUCKET=epicstaff DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=150mb
  AVATAR_URL_SIGNING_SECRET="$avatar_signing_secret"
)

# The live tests' stand-in Django listens on 127.0.0.1:8000. nginx sends Django's requests to each
# server's own port, from DJANGO_PORT + 1 up (19-render-django-upstream.envsh), so with one server
# those tests set DJANGO_PORT one below the stand-in's.
live_django_port=7999

# Fills docker_arguments with the stack's nginx environment, overridden by the NAME=value
# arguments, and the mounts the image's entrypoint needs: the templates, every hook and the
# throwaway certificates. An argument "unset:NAME" leaves NAME out entirely; "certificates:DIR"
# mounts DIR as /etc/nginx/certs instead, "templates:DIR" DIR as /etc/nginx/templates, and
# "network:NAME" attaches the container to the network NAME instead of none.
docker_arguments=()
set_docker_arguments() {
  local assignment argument hook unset_names=" " certificates_dir="$work_dir/certs"
  local templates_dir="$nginx_dir/templates" network=none
  for argument in "$@"; do
    case "$argument" in
      unset:*) unset_names="$unset_names${argument#unset:} " ;;
      certificates:*) certificates_dir=${argument#certificates:} ;;
      templates:*) templates_dir=${argument#templates:} ;;
      network:*) network=${argument#network:} ;;
    esac
  done
  docker_arguments=(--network "$network")
  for assignment in NGINX_ENTRYPOINT_QUIET_LOGS=1 "${stack_environment[@]}" "$@"; do
    case "$assignment" in unset:* | certificates:* | templates:* | network:*) continue ;; esac
    case "$unset_names" in *" ${assignment%%=*} "*) continue ;; esac
    docker_arguments+=(-e "$assignment")
  done
  docker_arguments+=(-v "$templates_dir:/etc/nginx/templates:ro")
  for hook in "${hooks[@]}"; do
    docker_arguments+=(-v "$hooks_dir/$hook:/docker-entrypoint.d/$hook:ro")
  done
  docker_arguments+=(-v "$certificates_dir:/etc/nginx/certs:ro")
  # As the stack mounts it. Only when present: Docker would create a missing one on the host.
  if [ -d "$platform_dir" ]; then
    docker_arguments+=(-v "$platform_dir:/usr/share/nginx/plugin-platform:ro")
  fi
}

# Starts the image's entrypoint with `nginx -T` and the environment of set_docker_arguments.
# The rendered configuration goes to $work_dir/out, messages to $work_dir/err; returns the
# container's exit status.
render() {
  set_docker_arguments "$@"
  docker run --rm "${docker_arguments[@]}" "$image" nginx -T > "$work_dir/out" 2> "$work_dir/err"
}

# The rendered configuration without comment lines, so a comment never satisfies a check.
directives() { grep -v '^[[:space:]]*#' "$work_dir/out" || true; }
has_directive() { directives | grep -qF -- "$1"; }

# $1 = description; the rest = overrides. Passes when nginx accepts the configuration; returns
# non-zero otherwise, so a caller can skip the checks on its output.
expect_valid() {
  local description=$1 status=0
  shift
  render "$@" || status=$?
  if [ "$status" -eq 0 ]; then
    pass "$description"
  else
    fail "$description (exit $status): $(tail -n 3 "$work_dir/err" | tr '\n' ' ')"
  fi
  return "$status"
}

# $1 = description, $2 = the exit status, $3 = text the error must contain; the rest = overrides.
# Passes when a hook stops the container with that status and that error.
expect_stopped() {
  local description=$1 expected_status=$2 message=$3 status=0
  shift 3
  render "$@" || status=$?
  if [ "$status" -eq "$expected_status" ] && grep -qF -- "$message" "$work_dir/err"; then
    pass "$description"
  else
    fail "$description (exit $status): $(tail -n 3 "$work_dir/err" | tr '\n' ' ')"
  fi
}

# $1 = description, $2 = text the error must contain; the rest = overrides. Passes when the
# container stops with exit status 64 and that error, as an envsh does for a value it refuses.
expect_refused() {
  local description=$1 message=$2
  shift 2
  expect_stopped "$description" 64 "$message" "$@"
}

# $1 = description; the rest = directive texts that must all be in the last rendered configuration.
expect_directives() {
  local description=$1 text
  shift
  for text in "$@"; do
    if ! has_directive "$text"; then
      fail "$description: missing [$text]"
      return
    fi
  done
  pass "$description"
}

# Reads `nginx -T` output and prints every directive of the configuration nginx loads from
# default.conf, includes expanded, one per line: "<server>\t<location>\t<directive>". <server> is
# the server block's ordinal (1 is EpicStaff's own; 0 outside any server), <location> the
# enclosing location ("" at server level; a directive in an `if` or `limit_except` block counts
# for its location). Block openings are not printed. Quotes and comments are honoured, so a `;`
# or a brace inside a header value or a JSON body is no edge.
read -r -d '' flatten_program << 'AWK' || :
/^# configuration file .*:$/ {
  file = substr($0, 22, length($0) - 22)
  line_count[file] = 0
  next
}
file != "" { line_count[file]++; lines[file, line_count[file]] = $0 }
END { scan("/etc/nginx/conf.d/default.conf") }

function scan(name,    i, k, line, c, quote, word) {
  for (i = 1; i <= line_count[name]; i++) {
    line = lines[name, i]
    for (k = 1; k <= length(line); k++) {
      c = substr(line, k, 1)
      if (quote != "") {
        word = word c
        if (c == "\\") { k++; word = word substr(line, k, 1) }
        else if (c == quote) quote = ""
        continue
      }
      if (c == "#") break
      if (c == " " || c == "\t" || c == ";" || c == "{" || c == "}") {
        if (word != "") { words[++word_count] = word; word = "" }
        if (c == ";" || c == "{" || c == "}") statement(c)
        continue
      }
      if (word == "" && (c == "\"" || c == "'")) quote = c
      word = word c
    }
    if (quote != "") word = word "\n"
    else if (word != "") { words[++word_count] = word; word = "" }
  }
}

function statement(terminator,    d, text, target) {
  if (terminator == "}") {
    depth--
  } else if (word_count == 0) {
    return
  } else if (terminator == "{") {
    depth++
    kind[depth] = words[1]
    if (depth == 1 && words[1] == "server") server_count++
    location_name[depth] = ""
    if (words[1] == "location") {
      location_name[depth] = words[2]
      for (d = 3; d <= word_count; d++) location_name[depth] = location_name[depth] " " words[d]
    }
  } else if (words[1] == "include" && (words[2] in line_count)) {
    target = words[2]
    word_count = 0
    scan(target)
  } else {
    text = words[1]
    for (d = 2; d <= word_count; d++) text = text " " words[d]
    print (depth >= 1 && kind[1] == "server" ? server_count : 0) "\t" enclosing_location() "\t" text
  }
  word_count = 0
}

function enclosing_location(    d) {
  for (d = depth; d >= 2; d--) if (kind[d] == "location") return location_name[d]
  return ""
}
AWK

# Reads the flattened configuration and checks every location of EpicStaff's own server (server 1,
# or the server -v server names: the tunnel listener's is checked the same way) that proxies: one
# line "<location> -> <proxy_pass target>: <problem>" per broken rule, then "checked <n> <m>" (how
# many proxy anywhere but Django, how many to Django). The rules:
#   - only Django gets the browser's cookies and may set or clear one: elsewhere Cookie is cleared
#     and Set-Cookie and Clear-Site-Data hidden;
#   - nginx's own X-Frame-Options is the only one: every proxying location hides the upstream's.
# A location's proxy_set_header and proxy_hide_header lines replace the server's when it has any,
# and only then; the check applies nginx's inheritance the same way.
read -r -d '' main_server_check_program << 'AWK' || :
BEGIN { FS = "\t"; if (server == "") server = 1 }
$1 != server { next }
{
  location = $2
  split($3, word, " ")
  if (!(location in seen)) { seen[location] = 1; order[++count] = location }
  if (word[1] == "proxy_pass") target[location] = word[2]
  if (word[1] == "proxy_set_header") {
    sets_headers[location] = 1
    if (tolower(word[2]) == "cookie" && (word[3] == "\"\"" || word[3] == "''")) clears[location] = 1
  }
  if (word[1] == "proxy_hide_header") {
    hides_headers[location] = 1
    hidden[location, tolower(word[2])] = 1
  }
}

function hides(location, name) {
  if (!(location in hides_headers)) location = ""
  return ((location, name) in hidden)
}

function clears_cookie(location) {
  if (!(location in sets_headers)) location = ""
  return (location in clears)
}

END {
  for (i = 1; i <= count; i++) {
    location = order[i]
    if (location == "" || !(location in target)) continue
    label = location " -> " target[location]
    if (!hides(location, "x-frame-options")) print label ": passes X-Frame-Options through"
    if (target[location] ~ /^http:\/\/backend_(stream_)?server(\/|$)/) { django++; continue }
    elsewhere++
    if (!clears_cookie(location)) print label ": passes the browser's Cookie on"
    if (!hides(location, "set-cookie")) print label ": passes Set-Cookie through"
    if (!hides(location, "clear-site-data")) print label ": passes Clear-Site-Data through"
  }
  print "checked " elsewhere + 0 " " django + 0
}
AWK

flatten_configuration() { # $1 = a file of `nginx -T` output
  awk "$flatten_program" "$1"
}

main_server_violations() { # $1 = a file of `nginx -T` output, $2 = the server (default 1)
  flatten_configuration "$1" | awk -v server="${2:-1}" "$main_server_check_program"
}

# $1 = description. Checks the last rendered configuration: the refresh cookie (Path=/ on HTTPS)
# reaches Django only, never the frontend, realtime, webhooks, the auditor or a chat service that
# may run outside the stack; none of them can set a cookie on EpicStaff's host; and nginx's
# X-Frame-Options is the only one.
expect_only_django_cookies() {
  local result violations counts elsewhere django
  result=$(main_server_violations "$work_dir/out")
  violations=$(printf '%s\n' "$result" | grep -v '^checked ' || true)
  counts=$(printf '%s\n' "$result" | sed -n 's/^checked //p')
  elsewhere=${counts% *}
  django=${counts#* }
  if [ -n "$violations" ]; then
    fail "$1: $(printf '%s\n' "$violations" | paste -sd ';' -)"
  elif [ "$elsewhere" -eq 0 ] || [ "$django" -eq 0 ]; then
    fail "$1: found no proxied location in EpicStaff's server ($elsewhere elsewhere, $django to Django)"
  else
    pass "$1 ($elsewhere locations proxy elsewhere without cookies either way, $django proxy to Django)"
  fi
}

# Reads the flattened configuration twice (the file name, twice) and describes the server(s) that
# listen on -v port, the webhook tunnel listener, one line each, for an exact comparison: "servers
# <n>", the server level's listen, server_name, return, rewrite and ssl_* directives as "server
# <directive>", and each location as "location <name> -> <proxy_pass target or return>". A
# redirect, a TLS setting, another listen or another route shows up as a line of its own.
read -r -d '' tunnel_listener_program << 'AWK' || :
BEGIN { FS = "\t" }
NR == FNR {
  if ($3 == "listen " port && !($1 in tunnel)) { tunnel[$1] = 1; servers++ }
  next
}
!($1 in tunnel) { next }
{
  split($3, word, " ")
  if ($2 == "") {
    if (word[1] ~ /^(listen|server_name|return|rewrite|ssl_.*)$/) print "server " $3
    next
  }
  if (word[1] == "proxy_pass" || word[1] == "return" || word[1] == "rewrite") answer[$2] = answer[$2] " " $3
  if (!($2 in seen)) { seen[$2] = 1; order[++count] = $2 }
}
END {
  print "servers " servers + 0
  for (i = 1; i <= count; i++) {
    label = answer[order[i]]
    sub(/^ (proxy_pass )?/, "", label)
    print "location " order[i] " -> " label
  }
}
AWK

# $1 = a file of `nginx -T` output; prints the tunnel listener's description, sorted.
tunnel_listener_description() {
  flatten_configuration "$1" > "$work_dir/flat"
  awk -v port="$tunnel_port" "$tunnel_listener_program" "$work_dir/flat" "$work_dir/flat" | LC_ALL=C sort
}

# $1 = description, $2 = PLUGINS_ENABLED of the last rendered configuration. Passes when exactly one
# server listens on the webhook service's NGROK_TARGET_PORT, plain http whatever NGINX_SSL_MODE (no
# TLS, no redirect), and serves the tunnel routes and a 404 for everything else; with plugins on it
# also refuses the plugins subnet before choosing a location. Its proxied locations follow the
# cookie rule of EpicStaff's own server.
expect_tunnel_listener() {
  local found expected server result violations
  found=$(tunnel_listener_description "$work_dir/out")
  expected=$(
    printf '%s\n' "servers 1" "server listen $tunnel_port" "server server_name _" \
      "location ^~ /webhooks/ -> http://webhook_server" \
      "location ^~ /voice/ -> http://realtime_server" \
      "location /voice/stream -> http://realtime_server" \
      "location / -> return 404"
    if [ "$2" = true ]; then
      echo "server return 403"
    fi
  )
  expected=$(printf '%s\n' "$expected" | LC_ALL=C sort)
  if [ "$found" != "$expected" ]; then
    fail "$1: the server on $tunnel_port is [$(printf '%s\n' "$found" | paste -sd ';' -)], not [$(printf '%s\n' "$expected" | paste -sd ';' -)]"
    return
  fi
  server=$(awk -F '\t' -v listen="listen $tunnel_port" '$3 == listen { print $1; exit }' "$work_dir/flat")
  result=$(main_server_violations "$work_dir/out" "$server")
  violations=$(printf '%s\n' "$result" | grep -v '^checked ' || true)
  if [ -n "$violations" ] || [ "$(printf '%s\n' "$result" | sed -n 's/^checked //p')" != "3 0" ]; then
    fail "$1: the tunnel listener's routes break the cookie rule: $(printf '%s\n' "$result" | paste -sd ';' -)"
  else
    pass "$1"
  fi
}

# Reads the flattened configuration twice (the file name, twice) and checks every location of the
# plugin hosts' server (the one whose server_name captures plugin_identifier) that proxies and
# answers the browser (an `internal` one answers an auth_request subrequest only, whose headers
# never reach it): one line "<location> -> <proxy_pass target>: <problem>" per broken rule, then
# "checked <n>". On a plugin host nothing proxied may get the browser's cookies, or set or clear
# one, Django included: Clear-Site-Data from a plugin host clears the cookies of the whole
# registrable domain, EpicStaff's refresh cookie among them. Every one also hides the upstream's
# X-Frame-Options. A location with proxy_pass_request_headers off passes no Cookie on either.
# Inheritance as in the main server's check.
read -r -d '' plugin_hosts_check_program << 'AWK' || :
BEGIN { FS = "\t" }
NR == FNR {
  if ($3 ~ /^server_name "~\^[a-z0-9-]*\(\?<plugin_identifier>/) plugin_server = $1
  next
}
$1 != plugin_server { next }
{
  location = $2
  split($3, word, " ")
  if (!(location in seen)) { seen[location] = 1; order[++count] = location }
  if (word[1] == "internal") internal[location] = 1
  if (word[1] == "proxy_pass") target[location] = word[2]
  if (word[1] == "proxy_pass_request_headers" && word[2] == "off") no_request_headers[location] = 1
  if (word[1] == "proxy_set_header") {
    sets_headers[location] = 1
    if (tolower(word[2]) == "cookie" && (word[3] == "\"\"" || word[3] == "''")) clears[location] = 1
  }
  if (word[1] == "proxy_hide_header") {
    hides_headers[location] = 1
    hidden[location, tolower(word[2])] = 1
  }
}

function hides(location, name) {
  if (!(location in hides_headers)) location = ""
  return ((location, name) in hidden)
}

function passes_no_cookie(location) {
  if (location in no_request_headers) return 1
  if (!(location in sets_headers)) location = ""
  return (location in clears)
}

END {
  for (i = 1; i <= count; i++) {
    location = order[i]
    if (location == "" || !(location in target) || (location in internal)) continue
    checked++
    label = location " -> " target[location]
    if (!passes_no_cookie(location)) print label ": passes the browser's Cookie on"
    if (!hides(location, "set-cookie")) print label ": passes Set-Cookie through"
    if (!hides(location, "clear-site-data")) print label ": passes Clear-Site-Data through"
    if (!hides(location, "x-frame-options")) print label ": passes X-Frame-Options through"
  }
  print "checked " checked + 0
}
AWK

# $1 = a file of `nginx -T` output; prints the plugin hosts' check's problems, sorted.
plugin_hosts_violations() {
  flatten_configuration "$1" > "$work_dir/flat"
  awk "$plugin_hosts_check_program" "$work_dir/flat" "$work_dir/flat" | { grep -v '^checked ' || true; } \
    | LC_ALL=C sort
}

# $1 = description, $2 = how many proxied locations the plugin hosts' server must have. Checks the
# last rendered configuration (plugins on).
expect_plugin_hosts_cookie_free() {
  local problems checked
  problems=$(plugin_hosts_violations "$work_dir/out")
  checked=$(awk "$plugin_hosts_check_program" "$work_dir/flat" "$work_dir/flat" | sed -n 's/^checked //p')
  if [ -n "$problems" ]; then
    fail "$1: $(printf '%s\n' "$problems" | paste -sd ';' -)"
  elif [ "$checked" != "$2" ]; then
    fail "$1: found $checked proxied location(s) on the plugin hosts, not $2"
  else
    pass "$1 ($checked proxied locations, none passes a cookie either way, Clear-Site-Data or X-Frame-Options)"
  fi
}

# Reads the flattened configuration twice (the file name, twice) and checks the plugin hosts'
# server (the one whose server_name captures plugin_identifier): every answer the gateway gives
# itself instead of the plugin's carries X-EpicStaff-Gateway-Deny, set with `always` (each named
# error page of any of its locations, and each named location that returns 4xx or 5xx), and /api/
# hides the header from the plugin's own answers. A named error page that proxies (a frontend
# development server's page, in development mode) answers with the plugin's own content: it must
# hide the header instead, like /api/, and never set it. Prints one line per problem, then
# "checked <n>": the answering locations it found that answer for the gateway.
read -r -d '' gateway_deny_check_program << 'AWK' || :
BEGIN { FS = "\t" }
NR == FNR {
  if ($3 ~ /^server_name "~\^[a-z0-9-]*\(\?<plugin_identifier>/) plugin_server = $1
  next
}
$1 != plugin_server { next }
{
  last = split($3, word, " ")
  if (word[1] == "error_page" && substr(word[last], 1, 1) == "@") answering[word[last]] = 1
  if (substr($2, 1, 1) == "@" && word[1] == "return" && word[2] ~ /^[45][0-9][0-9]$/) answering[$2] = 1
  if (substr($2, 1, 1) == "@" && word[1] == "proxy_pass") proxying[$2] = 1
  if (word[1] == "add_header" && tolower(word[2]) == "x-epicstaff-gateway-deny" && word[last] == "always") marked[$2] = 1
  if (word[1] == "proxy_hide_header" && tolower(word[2]) == "x-epicstaff-gateway-deny") hides[$2] = 1
}
END {
  for (location in answering) {
    if (location in proxying) {
      if (location in marked) print location ": marks the plugin's own answer as the gateway's"
      if (!(location in hides)) print location ": passes a plugin's X-EpicStaff-Gateway-Deny on"
      continue
    }
    count++
    if (!(location in marked)) print location ": answers without X-EpicStaff-Gateway-Deny"
  }
  if (!(("^~ /api/") in hides)) print "^~ /api/: passes a plugin's X-EpicStaff-Gateway-Deny on"
  print "checked " count + 0
}
AWK

# $1 = a file of `nginx -T` output; prints the gateway deny check's problems, sorted.
gateway_deny_problems() {
  flatten_configuration "$1" > "$work_dir/flat"
  awk "$gateway_deny_check_program" "$work_dir/flat" "$work_dir/flat" | { grep -v '^checked ' || true; } \
    | LC_ALL=C sort
}

# $1 = description. Checks the last rendered configuration (plugins on).
expect_gateway_denies_marked() {
  local problems answering
  problems=$(gateway_deny_problems "$work_dir/out")
  answering=$(awk "$gateway_deny_check_program" "$work_dir/flat" "$work_dir/flat" | sed -n 's/^checked //p')
  if [ -n "$problems" ]; then
    fail "$1: $(printf '%s\n' "$problems" | paste -sd ';' -)"
  elif [ "$answering" -lt 4 ]; then
    fail "$1: found only $answering locations that answer for the gateway"
  else
    pass "$1 ($answering locations answer for the gateway, all marked; hidden from the plugin)"
  fi
}

# Reads the flattened configuration twice (the file name, twice) and checks the three headers the
# listeners for plugin credentials add for Django, in the internal API listener (8081) and, with
# -v development=true, the development API listener (8082):
#   - X-Plugin-Network-Secret, which tells Django a request came through one of them (plugin keys
#     authenticate only with it): the rendered PLUGINS_GATEWAY_SECRET (-v secret, quoted as
#     rendered), never a variable a caller could fill;
#   - X-EpicStaff-On-Behalf-Of: the caller's own header;
#   - X-Plugin-Development-Listener: $plugin_development_listener, which only the listener servers
#     set, each once at server level, to a literal: "" on 8081 (no header sent), 1 on 8082.
# Each is set exactly once in each listener's ^~ /api/, which passes none of the caller's own
# headers on, and nowhere else to a value (elsewhere they are only blanked, see the next check).
# Prints one line per problem, then "checked <listeners>".
read -r -d '' internal_headers_check_program << 'AWK' || :
BEGIN {
  FS = "\t"
  expected_value["8081"] = "\"\""
  expected_value["8082"] = "1"
}
NR == FNR {
  if ($3 == "listen 8081" || $3 == "listen 8082") listener[$1] = substr($3, 8)
  next
}
{
  in_listener = ($1 in listener)
  in_api = (in_listener && $2 == "^~ /api/")
  if (in_api && $3 == "proxy_pass_request_headers off") headers_off[$1] = 1
  split($3, word, " ")
  if (index($3, "$plugin_development_listener") > 0) {
    if (word[1] == "set" && word[2] == "$plugin_development_listener" && in_listener && $2 == "") {
      development_sets[$1]++
      development_value[$1] = word[3]
    } else if (!(in_api && word[1] == "proxy_set_header" && tolower(word[2]) == "x-plugin-development-listener")) {
      print "$plugin_development_listener used outside a listener's server level and /api/ (server " $1 ", location [" $2 "]): " $3
    }
  }
  if (word[1] != "proxy_set_header") next
  name = tolower(word[2])
  if (name != "x-plugin-network-secret" && name != "x-epicstaff-on-behalf-of" \
    && name != "x-plugin-development-listener") next
  if (!in_api) {
    if (word[3] != "\"\"" && word[3] != "''")
      print "set outside the listeners' /api/ (server " $1 ", location [" $2 "]): " $3
    next
  }
  count[$1, name]++
  value[$1, name] = substr($3, length(word[1]) + length(word[2]) + 3)
}
# wanted_label names the expected value in a problem line; the secret's is never printed.
function expect_header(server, label, name, shown, wanted, wanted_label) {
  if (count[server, name] != 1)
    print shown " is set " count[server, name] + 0 " times in " label
  else if (value[server, name] != wanted)
    print shown " is " value[server, name] " in " label ", not " wanted_label
}
END {
  for (server in listener) {
    port = listener[server]
    ports[port]++
    label = "the " port " listener's /api/"
    if (!headers_off[server]) print label " passes the caller's headers on"
    expect_header(server, label, "x-plugin-network-secret", "X-Plugin-Network-Secret", "\"" secret "\"", "PLUGINS_GATEWAY_SECRET")
    expect_header(server, label, "x-epicstaff-on-behalf-of", "X-EpicStaff-On-Behalf-Of", "$http_x_epicstaff_on_behalf_of", "the caller's header")
    expect_header(server, label, "x-plugin-development-listener", "X-Plugin-Development-Listener", "$plugin_development_listener", "$plugin_development_listener")
    if (development_sets[server] != 1)
      print "$plugin_development_listener is set " development_sets[server] + 0 " times by the " port " listener"
    else if (development_value[server] != expected_value[port])
      print "$plugin_development_listener is " development_value[server] " on " port ", not " expected_value[port]
  }
  if (ports["8081"] != 1) print ports["8081"] + 0 " servers listen on 8081, not 1"
  if (development == "true" && ports["8082"] != 1) print ports["8082"] + 0 " servers listen on 8082, not 1"
  if (development != "true" && ports["8082"] != 0) print "a server listens on 8082 with development mode off"
  print "checked " (ports["8081"] + ports["8082"])
}
AWK

# $1 = a file of `nginx -T` output, $2 = whether development mode is on (true or false); prints the
# internal header check's problems. Also: no line of the configuration but the listeners' `set` and
# their /api/'s header names $plugin_development_listener (no map or geo may fill it).
internal_header_problems() {
  flatten_configuration "$1" > "$work_dir/flat"
  awk -v secret="$gateway_secret" -v development="$2" "$internal_headers_check_program" \
    "$work_dir/flat" "$work_dir/flat" | { grep -v '^checked ' || true; }
  grep -v '^[[:space:]]*#' "$1" | grep -F '$plugin_development_listener' \
    | grep -vE '^[[:space:]]*set \$plugin_development_listener (""|1);$' \
    | grep -vE '^[[:space:]]*proxy_set_header X-Plugin-Development-Listener \$plugin_development_listener;$' \
    | sed 's/^[[:space:]]*/$plugin_development_listener named elsewhere: /' || true
}

# $1 = description, $2 = whether development mode is on. Checks the last rendered configuration
# (plugins on).
expect_internal_headers() {
  local problems
  problems=$(internal_header_problems "$work_dir/out" "$2")
  if [ -n "$problems" ]; then
    fail "$1: $(printf '%s\n' "$problems" | paste -sd ';' -)"
  else
    pass "$1"
  fi
}

# Every spelling of a header name with - or _ between its words, in lower case, one per line: with
# underscores_in_headers on, nginx passes each as a header of its own and Django folds them into
# one.
spellings_of() { # $1 = header name
  local rest word spelling
  local -a spellings next
  rest=$(printf '%s' "$1" | awk '{ print tolower($0) }')
  spellings=("${rest%%-*}")
  while [ "$rest" != "${rest#*-}" ]; do
    rest=${rest#*-}
    word=${rest%%-*}
    next=()
    for spelling in "${spellings[@]}"; do next+=("$spelling-$word" "${spelling}_$word"); done
    spellings=("${next[@]}")
  done
  printf '%s\n' "${spellings[@]}"
}
plugin_internal_header_spellings=$(
  {
    spellings_of X-Plugin-Network-Secret
    spellings_of X-EpicStaff-On-Behalf-Of
    spellings_of X-Plugin-Development-Listener
  } | paste -sd ' ' -
)

# The start of a check over the flattened configuration of every server, which the check's own
# rules and END follow: it keys each line "<server> SUBSEP <location>" (key; location "" is the
# server level, server 0 the http level), lists the keys in the order they appear (order,
# location_count), splits the directive into word, and records each key's proxy_pass target,
# proxy_pass_request_headers and whether it sets any proxy_set_header. nginx's inheritance:
# header_level is the level whose proxy_set_header lines a location sends (its own when it has
# any, else its server's when that has any, else the http level's); passes_caller_headers applies
# proxy_pass_request_headers, which each level inherits on its own.
read -r -d '' proxied_location_program << 'AWK' || :
BEGIN { FS = "\t" }
{
  key = $1 SUBSEP $2
  if (!(key in seen)) { seen[key] = 1; order[++location_count] = key }
  split($3, word, " ")
  if (word[1] == "proxy_pass") target[key] = word[2]
  if (word[1] == "proxy_pass_request_headers") passes[key] = word[2]
  if (word[1] == "proxy_set_header") sets_headers[key] = 1
}
function header_level(server, location) {
  if ((server SUBSEP location) in sets_headers) return server SUBSEP location
  if ((server SUBSEP "") in sets_headers) return server SUBSEP ""
  return 0 SUBSEP ""
}
function passes_caller_headers(server, location,    value) {
  value = "on"
  if ((0 SUBSEP "") in passes) value = passes[0 SUBSEP ""]
  if ((server SUBSEP "") in passes) value = passes[server SUBSEP ""]
  if ((server SUBSEP location) in passes) value = passes[server SUBSEP location]
  return value != "off"
}
AWK

# Reads the flattened configuration and checks every location that proxies to Django
# (backend_server) and passes the caller's headers on (no proxy_pass_request_headers off): it
# must blank every spelling of the three listener headers (-v spellings), so no caller of a
# public server can send Django any of them. Inheritance as proxied_location_program models it.
# Prints one line per location that passes a spelling on, then "checked <n> <m>": how many such
# locations it checked, and how many proxy to Django without the caller's headers.
read -r -d '' django_header_strip_check_program << 'AWK' || :
BEGIN { wanted_count = split(spellings, wanted, " ") }
word[1] == "proxy_set_header" && (word[3] == "\"\"" || word[3] == "''") { blanked[key, tolower(word[2])] = 1 }
END {
  for (i = 1; i <= location_count; i++) {
    split(order[i], part, SUBSEP)
    if (part[2] == "" || target[order[i]] !~ /^http:\/\/backend_(stream_)?server(\/|$)/) continue
    if (!passes_caller_headers(part[1], part[2])) { closed++; continue }
    checked++
    level = header_level(part[1], part[2])
    missing = ""
    for (w = 1; w <= wanted_count; w++) if (!((level, wanted[w]) in blanked)) missing = missing " " wanted[w]
    if (missing != "") print "server " part[1] " [" part[2] "] passes on:" missing
  }
  print "checked " checked + 0 " " closed + 0
}
AWK
django_header_strip_check_program="$proxied_location_program
$django_header_strip_check_program"

# $1 = a file of `nginx -T` output; prints the Django header check's problems, sorted.
django_header_problems() {
  flatten_configuration "$1" | awk -v spellings="$plugin_internal_header_spellings" \
    "$django_header_strip_check_program" | { grep -v '^checked ' || true; } | LC_ALL=C sort
}

# $1 = description, $2 = the least number of locations that must pass headers on to Django.
expect_django_headers_blanked() {
  local problems counts
  problems=$(django_header_problems "$work_dir/out")
  counts=$(flatten_configuration "$work_dir/out" | awk -v spellings="$plugin_internal_header_spellings" \
    "$django_header_strip_check_program" | sed -n 's/^checked //p')
  if [ -n "$problems" ]; then
    fail "$1: $(printf '%s\n' "$problems" | paste -sd ';' -)"
  elif [ "${counts% *}" -lt "$2" ]; then
    fail "$1: found only ${counts% *} locations that pass headers on to Django"
  else
    pass "$1 (${counts% *} locations pass headers on to Django and blank them, ${counts#* } pass none)"
  fi
}

# $1 = description, $2 = location (as written after `location`), $3 = directive without its ";".
# Passes when that location of the last rendered configuration has the directive itself. The
# texts go to awk through its environment, which keeps a backslash as written (-v would not).
expect_location_directive() {
  if flatten_configuration "$work_dir/out" \
    | expected_location=$2 expected_directive=$3 awk -F '\t' '
        $2 == ENVIRON["expected_location"] && $3 == ENVIRON["expected_directive"] { found = 1 }
        END { exit !found }'; then
    pass "$1"
  else
    fail "$1: [$2] has no [$3;]"
  fi
}

# Reads the flattened configuration twice (the file name, twice) and checks Strict-Transport-Security
# in EpicStaff's own server (server 1) and the plugin hosts' server (the one whose server_name
# captures plugin_identifier), location by location, the server level ("") among them: with
# -v enabled=true each sends hsts-true.snippet's header exactly once, with false none sends one. A
# location's add_header lines replace its server's, and the server's the http level's, only when
# it has any; the check applies that. Prints one line per problem, then "checked <n> <m>": how many
# locations of EpicStaff's server and of the plugin hosts' it checked.
read -r -d '' hsts_check_program << 'AWK' || :
BEGIN {
  FS = "\t"
  wanted = "add_header Strict-Transport-Security \"max-age=31536000; includeSubDomains\" always"
}
NR == FNR {
  if ($3 ~ /^server_name "~\^[a-z0-9-]*\(\?<plugin_identifier>/) plugin_server = $1
  next
}
{
  key = $1 SUBSEP $2
  split($3, word, " ")
  if (word[1] == "add_header") {
    adds[key] = 1
    if (tolower(word[2]) == "strict-transport-security") {
      sent[key]++
      if ($3 != wanted) other[key] = $3
    }
  }
  # plugin_server is unset with plugins off, and an unset variable compares equal to 0 (the http
  # level), hence the test for "".
  if (($1 == 1 || (plugin_server != "" && $1 == plugin_server)) && !(key in seen)) {
    seen[key] = 1
    order[++count] = key
  }
}
function header_level(server, location) {
  if ((server SUBSEP location) in adds) return server SUBSEP location
  if ((server SUBSEP "") in adds) return server SUBSEP ""
  return 0 SUBSEP ""
}
END {
  for (i = 1; i <= count; i++) {
    split(order[i], part, SUBSEP)
    label = (part[1] == 1 ? "EpicStaff's server" : "the plugin hosts' server") \
      " [" (part[2] == "" ? "server level" : part[2]) "]"
    level = header_level(part[1], part[2])
    times = sent[level] + 0
    if (enabled == "true" && times != 1) print label ": sends Strict-Transport-Security " times " times, not once"
    else if (enabled == "true" && (level in other)) print label ": sends " other[level]
    else if (enabled != "true" && times != 0) print label ": sends Strict-Transport-Security with NGINX_HSTS_ENABLED=false"
    if (part[1] == 1) main_count++
    else plugin_count++
  }
  print "checked " main_count + 0 " " plugin_count + 0
}
AWK

# $1 = a file of `nginx -T` output, $2 = its NGINX_HSTS_ENABLED (true or false); prints the HSTS
# check's problems, sorted.
hsts_problems() {
  flatten_configuration "$1" > "$work_dir/flat"
  awk -v enabled="$2" "$hsts_check_program" "$work_dir/flat" "$work_dir/flat" \
    | { grep -v '^checked ' || true; } | LC_ALL=C sort
}

# $1 = description, $2 = NGINX_HSTS_ENABLED of the last rendered configuration, $3 = whether it has
# the plugin hosts' server (true or false).
expect_hsts_rule() {
  local problems counts main_count plugin_count
  problems=$(hsts_problems "$work_dir/out" "$2")
  counts=$(awk -v enabled="$2" "$hsts_check_program" "$work_dir/flat" "$work_dir/flat" | sed -n 's/^checked //p')
  main_count=${counts% *}
  plugin_count=${counts#* }
  if [ -n "$problems" ]; then
    fail "$1: $(printf '%s\n' "$problems" | paste -sd ';' -)"
  elif [ "$main_count" -eq 0 ] || { [ "$3" = true ] && [ "$plugin_count" -eq 0 ]; } \
    || { [ "$3" = false ] && [ "$plugin_count" -ne 0 ]; }; then
    fail "$1: checked $main_count locations of EpicStaff's server and $plugin_count of the plugin hosts'"
  else
    pass "$1 ($main_count locations of EpicStaff's server, $plugin_count of the plugin hosts')"
  fi
}

# Reads `docker compose config` and prints how it wires one nginx service (-v service): "image
# <image>", "environment <NAME>", "hook <file name>" for each mount into /docker-entrypoint.d, and
# "healthcheck <command>" for a CMD-SHELL healthcheck, and "port <container port>" for each
# published port. Compose prints every service in one canonical layout (two spaces per level, keys
# sorted, every mount in the long syntax), which this relies on.
read -r -d '' compose_wiring_program << 'AWK' || :
$0 == "  " service ":" { in_service = 1; next }
!in_service { next }
/^[^ ]/ || /^  [^ ]/ { exit }
/^    [a-z_]+:/ {
  section = $1
  if (section == "image:") print "image " $2
  next
}
section == "environment:" && /^      [A-Za-z_][A-Za-z0-9_]*:/ {
  name = $1
  sub(/:$/, "", name)
  print "environment " name
}
section == "volumes:" && $1 == "target:" && index($2, "/docker-entrypoint.d/") == 1 {
  print "hook " substr($2, length("/docker-entrypoint.d/") + 1)
}
section == "ports:" && ($1 == "target:" || ($1 == "-" && $2 == "target:")) { print "port " $NF }
section == "healthcheck:" && /^      [a-z_]+:/ { in_test = ($1 == "test:"); next }
section == "healthcheck:" && in_test && /^        - / {
  item = substr($0, 11)
  if (item == "CMD-SHELL") shell = 1
  else if (shell) print "healthcheck " item
}
AWK

# $1 = compose file, $2 = service. --no-interpolate and an empty env file: no variable is read,
# and src/.env is never opened. Every profile, so a service that only `compose run` starts counts.
compose_nginx_wiring() {
  docker compose -f "$1" --env-file /dev/null --profile '*' config --no-interpolate 2> "$work_dir/compose-err" \
    | awk -v service="$2" "$compose_wiring_program"
}
# $1 = a wiring, $2 = image, environment, hook, healthcheck or port; prints its values of that kind,
# sorted.
wiring_values() {
  printf '%s\n' "$1" | sed -n "s/^$2 //p" | LC_ALL=C sort
}

for hook in "${hooks[@]}"; do
  if [ -x "$hooks_dir/$hook" ]; then
    pass "$hook is executable (the image's entrypoint skips it otherwise)"
  else
    fail "$hook is not executable: the image's entrypoint skips it"
  fi
done

# What starts nginx for a test starts it as the stack does: every hook in docker-entrypoint.d (a
# hook left out goes untested, and the configuration it would have changed with it), and every
# variable the stack passes (one left out renders a template the stack never renders, or stops
# nginx). This script and the two labs, which name their mounts and variables one by one.
expected_hooks=$(printf '%s\n' "${hooks[@]}" | LC_ALL=C sort)
stack_wiring=$(compose_nginx_wiring "$compose_file" epicstaff-nginx)
stack_variables=$(wiring_values "$stack_wiring" environment)
stack_healthcheck=$(wiring_values "$stack_wiring" healthcheck)
if [ -z "$stack_variables" ] || [ -z "$stack_healthcheck" ]; then
  fail "docker compose config shows no environment or healthcheck for epicstaff-nginx: $(tail -n 3 "$work_dir/compose-err" | tr '\n' ' ')"
fi
# $1 = whose wiring, $2 = the wiring.
expect_stack_wiring() {
  local missing
  if [ "$(wiring_values "$2" hook)" = "$expected_hooks" ]; then
    pass "$1 mounts every hook in docker-entrypoint.d, and no other"
  else
    fail "$1 mounts the hooks [$(wiring_values "$2" hook | paste -sd ' ' -)], not [$(printf '%s\n' "$expected_hooks" | paste -sd ' ' -)]"
  fi
  missing=$(printf '%s\n' "$stack_variables" | { grep -vxF -f <(wiring_values "$2" environment) || true; } \
    | paste -sd ' ' -)
  if [ -n "$stack_variables" ] && [ -z "$missing" ]; then
    pass "$1 sets every variable src/docker-compose.yaml passes to epicstaff-nginx"
  else
    fail "$1 does not set [$missing], which src/docker-compose.yaml passes to epicstaff-nginx"
  fi
}
expect_stack_wiring "src/docker-compose.yaml's epicstaff-nginx" "$stack_wiring"
# The webhook tunnel listener is for the webhook service's ngrok tunnel, which reaches it inside the
# Docker network: published, it would be one more way in from outside.
stack_ports=$(wiring_values "$stack_wiring" port | paste -sd ' ' -)
if [ -z "$stack_ports" ]; then
  fail "docker compose config shows no published port for epicstaff-nginx"
elif printf '%s\n' "$stack_ports" | tr ' ' '\n' | grep -qxF "$tunnel_port"; then
  fail "src/docker-compose.yaml publishes the webhook tunnel listener's port $tunnel_port (published: $stack_ports)"
else
  pass "src/docker-compose.yaml does not publish the webhook tunnel listener's port $tunnel_port (published: $stack_ports)"
fi

# webhook-network, as `docker compose config` prints it: "internal <network>" for an internal
# network, "member <network> <service>" for each network of each service, "alias <network>
# <service> <name>" for each of its names there, "webhook-host <service> <value>" for a service's
# WEBHOOK_HOST and "trusted-proxy-host <service> <value>" for its WEBHOOK_TRUSTED_PROXY_HOST.
# The tunnel listener trusts the X-Forwarded-For of this network alone, so
# anything on it can name any webhook sender: nginx and the webhook service (the ngrok agent) only,
# and no way out. nginx's name there must be on no other network, or Docker may answer it with
# another of nginx's addresses: the ngrok agent would reach a listener that is not there, and the
# webhook service would believe X-Real-IP from an address nginx never connects from. The webhook
# service's name there is the one nginx proxies to, for the same reason.
read -r -d '' compose_networks_program << 'AWK' || :
/^networks:$/ { part = "networks"; next }
/^services:$/ { part = "services"; next }
/^[^ ]/ { part = ""; next }
part == "networks" && /^  [^ ]/ { network = $1; sub(/:$/, "", network); next }
part == "networks" && $0 == "    internal: true" { print "internal " network }
part == "services" && /^  [^ ]/ { service = $1; sub(/:$/, "", service); section = ""; next }
part == "services" && /^    [a-z_]+:/ { section = $1; next }
part == "services" && section == "networks:" && /^      [^ ]/ {
  network = $1
  sub(/:$/, "", network)
  print "member " network " " service
}
part == "services" && section == "networks:" && /^          - / { print "alias " network " " service " " $2 }
part == "services" && section == "environment:" && $1 == "WEBHOOK_HOST:" { print "webhook-host " service " " $2 }
part == "services" && section == "environment:" && $1 == "WEBHOOK_TRUSTED_PROXY_HOST:" { print "trusted-proxy-host " service " " $2 }
AWK
docker compose -f "$compose_file" --env-file /dev/null --profile '*' config --no-interpolate 2> "$work_dir/compose-err" \
  | awk "$compose_networks_program" > "$work_dir/compose-networks"
webhook_network_members=$(sed -n 's/^member webhook-network //p' "$work_dir/compose-networks" | LC_ALL=C sort | paste -sd ' ' -)
if grep -qxF "internal webhook-network" "$work_dir/compose-networks" \
  && [ "$webhook_network_members" = "epicstaff-nginx webhook" ]; then
  pass "src/docker-compose.yaml: webhook-network is internal, and only epicstaff-nginx and webhook join it"
else
  fail "src/docker-compose.yaml: webhook-network must be internal and joined by epicstaff-nginx and webhook alone; members [$webhook_network_members], internal: $(grep -c '^internal webhook-network$' "$work_dir/compose-networks")"
fi
tunnel_alias_holders=$(awk -v name="$tunnel_alias" '$1 == "alias" && $4 == name { print $2 "/" $3 }
  $1 == "member" && $3 == name { print "service " name }' "$work_dir/compose-networks" | LC_ALL=C sort -u | paste -sd ' ' -)
if [ "$tunnel_alias_holders" = "webhook-network/epicstaff-nginx" ]; then
  pass "src/docker-compose.yaml: $tunnel_alias (the webhook service's NGROK_TARGET_HOST default) is nginx's name on webhook-network, and on no other network"
else
  fail "src/docker-compose.yaml: $tunnel_alias (the webhook service's NGROK_TARGET_HOST default) must be epicstaff-nginx's name on webhook-network alone, not [$tunnel_alias_holders]"
fi
webhook_upstream_alias=$(sed -n 's/^alias webhook-network webhook //p' "$work_dir/compose-networks" | paste -sd ' ' -)
webhook_upstream_holders=$(awk -v name="$webhook_upstream_alias" '$1 == "alias" && $4 == name { print $2 "/" $3 }' \
  "$work_dir/compose-networks" | LC_ALL=C sort -u | paste -sd ' ' -)
nginx_webhook_host=$(sed -n 's/^webhook-host epicstaff-nginx //p' "$work_dir/compose-networks")
if [ -n "$webhook_upstream_alias" ] && [ "$webhook_upstream_holders" = "webhook-network/webhook" ] \
  && [ "$nginx_webhook_host" = "$webhook_upstream_alias" ]; then
  pass "src/docker-compose.yaml: nginx proxies to the webhook service by its name on webhook-network alone ($webhook_upstream_alias)"
else
  fail "src/docker-compose.yaml: epicstaff-nginx's WEBHOOK_HOST [$nginx_webhook_host] must be the webhook service's one name on webhook-network [$webhook_upstream_alias], held by [$webhook_upstream_holders]"
fi
webhook_trusted_proxy_host=$(sed -n 's/^trusted-proxy-host webhook //p' "$work_dir/compose-networks")
hook_tunnel_alias=$(sed -n 's/^trusted_proxy_tunnel_name=//p' "$hooks_dir/18-check-trusted-proxies.envsh")
if [ "$webhook_trusted_proxy_host" = "$tunnel_alias" ] && [ "$hook_tunnel_alias" = "$tunnel_alias" ]; then
  pass "src/docker-compose.yaml's WEBHOOK_TRUSTED_PROXY_HOST for the webhook service and the name 18-check-trusted-proxies.envsh resolves are $tunnel_alias, nginx's name on webhook-network"
else
  fail "the webhook service's WEBHOOK_TRUSTED_PROXY_HOST in src/docker-compose.yaml [$webhook_trusted_proxy_host] and the name 18-check-trusted-proxies.envsh resolves [$hook_tunnel_alias] must both be $tunnel_alias"
fi
expect_stack_wiring "this script" "$(printf 'hook %s\n' "${hooks[@]}"; printf 'environment %s\n' "${stack_environment[@]%%=*}")"
for lab_service in "tests/gateway's nginx|$gateway_lab_compose_file|nginx" \
  "tests/development's nginx|$development_lab_compose_file|nginx" \
  "tests/development's nginx-off|$development_lab_compose_file|nginx-off" \
  "tests/development's nginx-unmarked|$development_lab_compose_file|nginx-unmarked"; do
  IFS='|' read -r label lab_compose_file service <<< "$lab_service"
  lab_wiring=$(compose_nginx_wiring "$lab_compose_file" "$service")
  expect_stack_wiring "$label" "$lab_wiring"
  lab_image=$(wiring_values "$lab_wiring" image)
  case "$lab_image" in
    # Named by a variable: its run.sh reads the stack's pin.
    *\$\{*) ;;
    "$image") pass "$label runs the stack's pinned nginx image" ;;
    *) fail "$label runs [$lab_image], not the stack's pinned [$image]" ;;
  esac
done

# The stack's TLS and HSTS hooks, as they run here: TLS on without a certificate, or with an empty
# one, stops nginx (16-check-ssl-mode.envsh, exit 1) and names the file; NGINX_HSTS_ENABLED is read
# like every other boolean (17-normalize-hsts-enabled.envsh).
mkdir "$work_dir/no-certs" "$work_dir/empty-key"
cp "$work_dir/certs/fullchain.pem" "$work_dir/empty-key/"
: > "$work_dir/empty-key/privkey.pem"
expect_stopped "NGINX_SSL_MODE=on without a certificate stops nginx, naming the file" 1 \
  "NGINX_SSL_MODE=on) but /etc/nginx/certs/fullchain.pem is missing or empty" \
  NGINX_SSL_MODE=on "certificates:$work_dir/no-certs"
expect_stopped "NGINX_SSL_MODE=on with an empty key stops nginx, naming the file" 1 \
  "NGINX_SSL_MODE=on) but /etc/nginx/certs/privkey.pem is missing or empty" \
  NGINX_SSL_MODE=on "certificates:$work_dir/empty-key"
if expect_valid "NGINX_HSTS_ENABLED=Yes is accepted" NGINX_HSTS_ENABLED=Yes PLUGINS_ENABLED=true; then
  expect_hsts_rule "NGINX_HSTS_ENABLED=Yes is read as true" true true
fi
expect_refused "NGINX_HSTS_ENABLED=maybe is refused" "NGINX_HSTS_ENABLED='maybe' is not a boolean" \
  NGINX_HSTS_ENABLED=maybe
expect_refused "an unset NGINX_HSTS_ENABLED is refused" "environment variable NGINX_HSTS_ENABLED is not set" \
  unset:NGINX_HSTS_ENABLED

# The import-job routes cap their body at DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE, which Django reads as a
# byte size (src/shared/humanize.py); 19-derive-knowledge-archive-size.envsh renders it in bytes
# and refuses what Django would refuse, and none and 0 (no cap, to nginx).
if expect_valid "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=150mb is accepted"; then
  expect_directives "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=150mb caps every import-job route at 157286400 bytes" \
    "location = /api/graphs/import-jobs/" "location = /api/source-collections/import-jobs/" \
    "location = /api/agent-definitions/import-jobs/" \
    "client_max_body_size 157286400;" "error_page 413 = @knowledge_archive_too_large;"
fi
if expect_valid "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=' 1.5 GB ' is accepted" \
  "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE= 1.5 GB "; then
  expect_directives "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=' 1.5 GB ' is read as 1610612736 bytes" \
    "client_max_body_size 1610612736;"
fi
if expect_valid "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=1048576 is accepted" \
  DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=1048576; then
  expect_directives "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=1048576 is read as bytes" \
    "client_max_body_size 1048576;"
fi
for value in none 0 150mib 150m mb -5mb; do
  expect_refused "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=$value is refused" \
    "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE='$value' is not a byte size" \
    "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE=$value"
done
expect_refused "an unset DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE is refused" \
  "DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE='' is not a byte size" unset:DJANGO_MAX_KNOWLEDGE_ARCHIVE_SIZE

# Every X-Forwarded-Proto nginx sets is $forwarded_proto (default.conf.template): $scheme tells
# Django http behind a load balancer that ends TLS, and the client's own header would let anyone
# claim https. The one exception is plugins-api-listener.snippet, which sends $scheme: only the
# plugins network (8081) and this machine (8082) reach those listeners, so no load balancer is in
# front of them, and the trust a load balancer gets must never extend to a plugin backend. The
# underscore spellings are only ever blanked (strip-underscore-forwarding-headers.snippet). Read
# from the templates, so a snippet that no combination renders counts too.
# $1 = a templates directory; prints "./<file>:<line>: <directive>" for each other value, then
# "checked <n>": how many set $forwarded_proto.
forwarded_proto_problems() {
  (cd "$1" && grep -rniE '^[[:space:]]*proxy_set_header[[:space:]]+X[-_]Forwarded[-_]Proto([[:space:]]|$)' .) \
    | awk '
      {
        text = $0
        sub(/^[^:]*:[0-9]+:[[:space:]]*/, "", text)
        place = substr($0, 1, index($0, ":"))
        rest = substr($0, length(place) + 1)
        place = place substr(rest, 1, index(rest, ":"))
      }
      text == "proxy_set_header X-Forwarded-Proto $forwarded_proto;" && place !~ /^\.\/plugins-api-listener\.snippet\.template:/ { sends++; next }
      text == "proxy_set_header X-Forwarded-Proto $scheme;" && place ~ /^\.\/plugins-api-listener\.snippet\.template:/ { next }
      text ~ /^proxy_set_header X(_Forwarded[-_]|-Forwarded_)Proto ""; *$/ { next }
      { print place " " text }
      END { print "checked " sends + 0 }'
}
# $1 = description, $2 = templates directory. Passes when no template sets another value, and at
# least one sets $forwarded_proto.
expect_forwarded_proto_rule() {
  local result problems sends
  result=$(forwarded_proto_problems "$2")
  problems=$(printf '%s\n' "$result" | { grep -v '^checked ' || true; })
  sends=$(printf '%s\n' "$result" | sed -n 's/^checked //p')
  if [ -n "$problems" ]; then
    fail "$1: $(printf '%s\n' "$problems" | paste -sd ';' -)"
  elif [ "$sends" -eq 0 ]; then
    fail "$1: no template sets X-Forwarded-Proto \$forwarded_proto"
  else
    pass "$1 ($sends set \$forwarded_proto)"
  fi
}
expect_forwarded_proto_rule "every X-Forwarded-Proto the templates set is \$forwarded_proto" "$nginx_dir/templates"
# The rule itself, on templates broken on purpose: one location back on $scheme, one passing the
# client's header on, one setting the dash spelling to nothing, and the plugin listeners trusting a
# proxy.
cp -R "$nginx_dir/templates" "$work_dir/broken-templates"
sed -i '0,/X-Forwarded-Proto \$forwarded_proto;/s//X-Forwarded-Proto $scheme;/' \
  "$work_dir/broken-templates/chat-true.snippet.template"
sed -i '0,/X-Forwarded-Proto \$scheme;/s//X-Forwarded-Proto $forwarded_proto;/' \
  "$work_dir/broken-templates/plugins-api-listener.snippet.template"
sed -i '0,/X-Forwarded-Proto \$forwarded_proto;/s//X-Forwarded-Proto $http_x_forwarded_proto;/' \
  "$work_dir/broken-templates/plugins-server-true.snippet.template"
sed -i '0,/X-Forwarded-Proto \$forwarded_proto;/s//X-Forwarded-Proto "";/' \
  "$work_dir/broken-templates/plugins-main-true.snippet.template"
broken_forwarded_proto=$(forwarded_proto_problems "$work_dir/broken-templates" | { grep -v '^checked ' || true; } \
  | sed 's/^\.\/\([^:]*\):[0-9]*: /\1 /' | LC_ALL=C sort)
expected_broken_forwarded_proto=$(printf '%s\n' \
  'chat-true.snippet.template proxy_set_header X-Forwarded-Proto $scheme;' \
  'plugins-api-listener.snippet.template proxy_set_header X-Forwarded-Proto $forwarded_proto;' \
  'plugins-main-true.snippet.template proxy_set_header X-Forwarded-Proto "";' \
  'plugins-server-true.snippet.template proxy_set_header X-Forwarded-Proto $http_x_forwarded_proto;' | LC_ALL=C sort)
if [ "$broken_forwarded_proto" = "$expected_broken_forwarded_proto" ]; then
  pass "the X-Forwarded-Proto rule names \$scheme, the client's header, a blank value and the plugin listeners' \$forwarded_proto"
else
  fail "the X-Forwarded-Proto rule on broken templates named [$(printf '%s\n' "$broken_forwarded_proto" | paste -sd ';' -)]"
fi
rm -rf "$work_dir/broken-templates"

# The rule above checks each value a template writes; it cannot see a location that writes none.
# Such a location passes the client's own X-Forwarded-Proto on unchanged, so anyone could claim
# https. Reads the flattened configuration and checks every location, in every server, that
# proxies and passes the client's headers on (no proxy_pass_request_headers off): it must send
# X-Forwarded-Proto exactly once, as $forwarded_proto. A plugin listener's (a server that listens
# on 8081 or 8082, plugins-api-listener.snippet) may send $scheme instead. Inheritance as
# proxied_location_program models it: a location that sets any header of its own gets none of its
# server's. Run on every combination the loops below render, which between them render every
# template that proxies. Prints one line "server <n> [<location>] -> <proxy_pass target>:
# <problem>" per broken location, then "checked <n> <m>": how many locations pass the client's
# headers on, and how many proxy without them.
read -r -d '' forwarded_proto_location_check_program << 'AWK' || :
$3 == "listen 8081" || $3 == "listen 8082" { plugin_listener[$1] = 1 }
word[1] == "proxy_set_header" && tolower(word[2]) == "x-forwarded-proto" {
  forwarded_proto_count[key]++
  forwarded_proto[key] = word[3]
}
END {
  for (i = 1; i <= location_count; i++) {
    split(order[i], part, SUBSEP)
    if (part[2] == "" || !(order[i] in target)) continue
    if (!passes_caller_headers(part[1], part[2])) { closed++; continue }
    checked++
    level = header_level(part[1], part[2])
    label = "server " part[1] " [" part[2] "] -> " target[order[i]]
    if (!(level in forwarded_proto))
      print label ": passes the client's X-Forwarded-Proto on"
    else if (forwarded_proto_count[level] != 1)
      print label ": sets X-Forwarded-Proto " forwarded_proto_count[level] " times"
    else if (forwarded_proto[level] != "$forwarded_proto" \
      && !(forwarded_proto[level] == "$scheme" && (part[1] in plugin_listener)))
      print label ": sends X-Forwarded-Proto " forwarded_proto[level]
  }
  print "checked " checked + 0 " " closed + 0
}
AWK
forwarded_proto_location_check_program="$proxied_location_program
$forwarded_proto_location_check_program"

# $1 = a file of `nginx -T` output; prints the X-Forwarded-Proto location rule's problems, sorted.
forwarded_proto_location_problems() {
  flatten_configuration "$1" | awk "$forwarded_proto_location_check_program" \
    | { grep -v '^checked ' || true; } | LC_ALL=C sort
}

# $1 = description, $2 = the least number of locations that must pass the client's headers on.
# Checks the last rendered configuration.
expect_forwarded_proto_locations() {
  local problems counts
  problems=$(forwarded_proto_location_problems "$work_dir/out")
  counts=$(flatten_configuration "$work_dir/out" | awk "$forwarded_proto_location_check_program" \
    | sed -n 's/^checked //p')
  if [ -n "$problems" ]; then
    fail "$1: $(printf '%s\n' "$problems" | paste -sd ';' -)"
  elif [ "${counts% *}" -lt "$2" ]; then
    fail "$1: found only ${counts% *} locations that pass the client's headers on"
  else
    pass "$1 (${counts% *} locations pass the client's headers on and send \$forwarded_proto, ${counts#* } pass none)"
  fi
}

# The location rule itself, on templates broken on purpose and rendered with chat, plugins and
# development mode on: one location without its X-Forwarded-Proto, although EpicStaff's server
# now sets one at server level (the location sets headers of its own, so it inherits none), one on
# $scheme, one setting it twice; and proxy_pass_request_headers off removed from the plugin hosts'
# platform config (it sends $forwarded_proto: fine), from their gateway check (it sends none:
# named) and from the plugin listeners' /api/ (their $scheme stays allowed).
broken_location_templates="$work_dir/broken-location-templates"
cp -R "$nginx_dir/templates" "$broken_location_templates"
sed -i '0,/X-Forwarded-Proto \$forwarded_proto;/{//d}' "$broken_location_templates/chat-true.snippet.template"
sed -i '0,/include \/etc\/nginx\/conf\.d\/hsts-\${NGINX_HSTS_ENABLED}\.snippet;/s//&\n    proxy_set_header X-Forwarded-Proto $forwarded_proto;/' \
  "$broken_location_templates/default.conf.template"
sed -i '/location \/media\/ {/,/}/s/X-Forwarded-Proto \$forwarded_proto;/X-Forwarded-Proto $scheme;/' \
  "$broken_location_templates/default.conf.template"
sed -i '/location \/static\/ {/,/}/{/X-Forwarded-Proto/p}' "$broken_location_templates/default.conf.template"
sed -i '/proxy_pass_request_headers off;/d' "$broken_location_templates/plugins-server-true.snippet.template" \
  "$broken_location_templates/plugins-api-listener.snippet.template"
if expect_valid "nginx -t: templates broken for the X-Forwarded-Proto location rule's self-test" \
  "templates:$broken_location_templates" PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true CHAT_ENABLED=true \
  "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.localhost" DJANGO_FRONTEND_BASE_URL=http://epicstaff.localhost \
  "$loopback_marker"; then
  found=$(forwarded_proto_location_problems "$work_dir/out" | sed 's/^server [0-9]* //' | LC_ALL=C sort)
  expected=$(printf '%s\n' \
    "[= /chat] -> http://frontend_server: passes the client's X-Forwarded-Proto on" \
    "[/media/] -> http://backend_server/media/: sends X-Forwarded-Proto \$scheme" \
    "[/static/] -> http://backend_server/static/: sets X-Forwarded-Proto 2 times" \
    "[= /_plugin_gateway_check] -> http://backend_server/api/plugin-gateway/check/: passes the client's X-Forwarded-Proto on" \
    | LC_ALL=C sort)
  if [ "$found" = "$expected" ]; then
    pass "the X-Forwarded-Proto location rule names a location without the header (not saved by the server's), one on \$scheme, one setting it twice and a check without proxy_pass_request_headers off, and allows the plugin listeners' \$scheme"
  else
    fail "the X-Forwarded-Proto location rule on broken templates named [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
fi
rm -rf "$broken_location_templates"

# NGINX_TRUSTED_PROXIES (18-check-trusted-proxies.envsh): each entry of a list, spaces around the
# commas allowed, becomes a trusted entry of the geo block; none, in any case, leaves only the
# default, so nothing is trusted.
# Prints the entries of the last rendered geo block that keys trust, one per line.
trusted_proxy_geo_entries() {
  directives | awk '/^geo \$realip_remote_addr \$trusted_proxy \{$/ { inside = 1; next }
    inside && /^\}/ { exit }
    inside && NF { sub(/^[[:space:]]+/, ""); print }'
}
# The real-IP module: the http level's lines follow NGINX_REAL_IP_ENABLED (real-ip-true.snippet)
# and so reach every server, the tunnel routes of EpicStaff's own too, but the tunnel listener: its
# server level declares lines of its own (webhook-network, for the ngrok agent), whatever the
# switch, and so never inherits the http level's list. No location declares any. Prints every
# real-IP directive of the last rendered configuration, sorted: "http <directive>" outside any
# server, otherwise "<server> <location, or server> <directive>", <server> being main
# (EpicStaff's), tunnel (the tunnel listener) or server-<n> for any other.
real_ip_directives() {
  flatten_configuration "$work_dir/out" > "$work_dir/flat"
  awk -F '\t' -v listen="listen $tunnel_port" '
    NR == FNR { if ($3 == listen) tunnel = $1; next }
    $3 ~ /^(set_real_ip_from|real_ip_header|real_ip_recursive) / {
      if ($1 == 0) { print "http " $3; next }
      server = ($1 == 1 ? "main" : ($1 == tunnel ? "tunnel" : "server-" $1))
      print server " " ($2 == "" ? "server" : $2) " " $3
    }' "$work_dir/flat" "$work_dir/flat" | LC_ALL=C sort
}
# $@ = the addresses NGINX_REAL_IP_ENABLED=true takes client addresses from (none: the switch is
# off); prints what real_ip_directives must print for them. The tunnel listener has no network to
# trust (the containers here have none), so it keeps only unix:, which no TCP connection matches.
expected_real_ip_directives() {
  local address
  {
    if [ $# -gt 0 ]; then
      for address in "$@"; do echo "http set_real_ip_from $address"; done
      echo "http real_ip_header X-Forwarded-For"
    fi
    echo "tunnel server set_real_ip_from unix:"
    echo "tunnel server real_ip_header X-Forwarded-For"
    echo "tunnel server real_ip_recursive on"
  } | LC_ALL=C sort
}
# $1 = description; the rest = as for expected_real_ip_directives. Checks the last rendered
# configuration.
expect_real_ip_directives() {
  local description=$1 found expected
  shift
  found=$(real_ip_directives)
  expected=$(expected_real_ip_directives "$@")
  if [ "$found" = "$expected" ]; then
    pass "$description"
  else
    fail "$description: [$(printf '%s\n' "$found" | paste -sd ';' -)], not [$(printf '%s\n' "$expected" | paste -sd ';' -)]"
  fi
}
if expect_valid "NGINX_TRUSTED_PROXIES with a list is accepted" PLUGINS_ENABLED=true \
  "NGINX_TRUSTED_PROXIES= 192.0.2.10 ,198.51.100.0/24, 10.235.1.0/24"; then
  geo_entries=$(trusted_proxy_geo_entries | paste -sd '|' -)
  if [ "$geo_entries" = "default 0;|192.0.2.10 1;|198.51.100.0/24 1;|10.235.1.0/24 1;" ]; then
    pass "NGINX_TRUSTED_PROXIES with a list trusts exactly its entries"
  else
    fail "NGINX_TRUSTED_PROXIES with a list renders the geo block [$geo_entries]"
  fi
  expect_real_ip_directives "NGINX_TRUSTED_PROXIES with a list, NGINX_REAL_IP_ENABLED=false: no X-Forwarded-For is believed anywhere, the tunnel routes of EpicStaff's server included; the tunnel listener keeps its own lines"
fi
if expect_valid "NGINX_TRUSTED_PROXIES=None is accepted" "NGINX_TRUSTED_PROXIES= None "; then
  geo_entries=$(trusted_proxy_geo_entries | paste -sd '|' -)
  if [ "$geo_entries" = "default 0;" ]; then
    pass "NGINX_TRUSTED_PROXIES=None trusts nobody"
  else
    fail "NGINX_TRUSTED_PROXIES=None renders the geo block [$geo_entries]"
  fi
  expect_real_ip_directives "NGINX_TRUSTED_PROXIES=None: no X-Forwarded-For is believed in EpicStaff's server, so it names no sender there"
  # This container has no network, so $tunnel_alias does not resolve: the tunnel listener fails
  # closed (no set_real_ip_from but unix:, checked just above), listens on every address, and says
  # so.
  if grep -qF "WARNING: the webhook tunnel listener (8083) trusts no X-Forwarded-For: the name $tunnel_alias does not resolve." "$work_dir/err" \
    && has_directive "listen $tunnel_port;"; then
    pass "without webhook-network, the tunnel listener trusts no X-Forwarded-For, listens on every address, and a start-up warning says so"
  else
    fail "without webhook-network, no start-up warning, or the tunnel listener does not listen on every address: $(tail -n 3 "$work_dir/err" | tr '\n' ' ')"
  fi
fi
# Values that would break, inject into or widen the rendered geo block, or that are not IPv4.
for trusted_proxies in "" " " "none, 192.0.2.10" \
  "192.0.2.10 192.0.2.11" "192.0.2.10;" "192.0.2.10 1; 0.0.0.0/0" "192.0.2.10"$'\n'"0.0.0.0/0" \
  "192.0.2.256" "192.0.2.010" "192.0.2" "192.0.2.0/33" "192.0.2.0/08" "192.0.2.0/" "/24" \
  "2001:db8::1" "lb.example.com" all '$remote_addr' "192.0.2.10 # x"; do
  expect_refused "NGINX_TRUSTED_PROXIES=$(printf '%q' "$trusted_proxies") is refused" \
    "ERROR: NGINX_TRUSTED_PROXIES=" "NGINX_TRUSTED_PROXIES=$trusted_proxies"
done
expect_refused "an unset NGINX_TRUSTED_PROXIES is refused" \
  "environment variable NGINX_TRUSTED_PROXIES is not set" unset:NGINX_TRUSTED_PROXIES
# A stray comma, the likeliest slip in a list, is refused naming its cause rather than an entry ''.
for trusted_proxies in "192.0.2.10," "192.0.2.10, " ",192.0.2.10" " , 192.0.2.10" "192.0.2.10,,192.0.2.11" \
  "192.0.2.10, ,192.0.2.11" ","; do
  expect_refused "NGINX_TRUSTED_PROXIES=$(printf '%q' "$trusted_proxies") is refused: an empty entry" \
    "NGINX_TRUSTED_PROXIES='$trusted_proxies' has an empty entry (a trailing, leading or doubled comma)." \
    "NGINX_TRUSTED_PROXIES=$trusted_proxies"
done
# A /0 range trusts every client; a CIDR with host bits set trusts its whole range, which is
# rarely what was meant. Both are refused, each naming the entry; the host-bits refusal names the
# range it would have trusted. A /32 and ranges written from their first address are accepted.
for trusted_proxies in 0.0.0.0/0 10.0.0.0/0 "192.0.2.10, 0.0.0.0/0"; do
  expect_refused "NGINX_TRUSTED_PROXIES=$(printf '%q' "$trusted_proxies") is refused: a /0 range is every client" \
    "holds '${trusted_proxies##* }', which is every address" "NGINX_TRUSTED_PROXIES=$trusted_proxies"
done
for case in "192.0.2.5/24|192.0.2.0/24" "10.0.0.1/8|10.0.0.0/8" "192.0.2.1/31|192.0.2.0/31" \
  "198.51.100.0/24, 192.0.2.130/25|192.0.2.128/25"; do
  trusted_proxies=${case%|*}
  expect_refused "NGINX_TRUSTED_PROXIES=$(printf '%q' "$trusted_proxies") is refused: host bits set, naming ${case#*|}" \
    "holds '${trusted_proxies##* }', whose address has host bits set: it would trust all of ${case#*|}" \
    "NGINX_TRUSTED_PROXIES=$trusted_proxies"
done
if expect_valid "NGINX_TRUSTED_PROXIES with /32, /31, /30, /24 and /1 ranges from their first address is accepted" \
  "NGINX_TRUSTED_PROXIES=192.0.2.5/32, 192.0.2.6/31, 192.0.2.4/30, 198.51.100.0/24, 128.0.0.0/1"; then
  geo_entries=$(trusted_proxy_geo_entries | paste -sd '|' -)
  if [ "$geo_entries" = "default 0;|192.0.2.5/32 1;|192.0.2.6/31 1;|192.0.2.4/30 1;|198.51.100.0/24 1;|128.0.0.0/1 1;" ]; then
    pass "those ranges are trusted as written"
  else
    fail "those ranges render the geo block [$geo_entries]"
  fi
fi

# NGINX_REAL_IP_ENABLED (18-check-trusted-proxies.envsh): on, one set_real_ip_from per entry of
# NGINX_TRUSTED_PROXIES at http level and X-Forwarded-For as the header, not recursive; off, no
# real-IP directive at http level, whatever is trusted. Either way the tunnel listener keeps its
# own lines and no location declares any (expect_real_ip_directives).
for trusted_proxies in none "192.0.2.10, 198.51.100.0/24"; do
  if expect_valid "NGINX_REAL_IP_ENABLED=false NGINX_TRUSTED_PROXIES=$(printf '%q' "$trusted_proxies") is accepted" \
    PLUGINS_ENABLED=true "NGINX_TRUSTED_PROXIES=$trusted_proxies"; then
    expect_real_ip_directives "NGINX_REAL_IP_ENABLED=false NGINX_TRUSTED_PROXIES=$(printf '%q' "$trusted_proxies") renders no real-IP directive but the tunnel listener's"
  fi
done
if expect_valid "NGINX_REAL_IP_ENABLED=Yes with a list is accepted" NGINX_REAL_IP_ENABLED=Yes PLUGINS_ENABLED=true \
  "NGINX_TRUSTED_PROXIES= 192.0.2.10 ,198.51.100.0/24, 10.235.1.0/24"; then
  expect_real_ip_directives "NGINX_REAL_IP_ENABLED=Yes takes client addresses from X-Forwarded-For of exactly the trusted entries, in every server but the tunnel listener, which keeps its own" \
    192.0.2.10 198.51.100.0/24 10.235.1.0/24
  geo_entries=$(trusted_proxy_geo_entries | paste -sd '|' -)
  if [ "$geo_entries" = "default 0;|192.0.2.10 1;|198.51.100.0/24 1;|10.235.1.0/24 1;" ]; then
    pass "NGINX_REAL_IP_ENABLED=Yes leaves the trusted proxies' geo block as it is"
  else
    fail "NGINX_REAL_IP_ENABLED=Yes renders the geo block [$geo_entries]"
  fi
fi
expect_refused "NGINX_REAL_IP_ENABLED=maybe is refused" "NGINX_REAL_IP_ENABLED='maybe' is not a boolean" \
  NGINX_REAL_IP_ENABLED=maybe "NGINX_TRUSTED_PROXIES=192.0.2.10"
expect_refused "an unset NGINX_REAL_IP_ENABLED is refused" "environment variable NGINX_REAL_IP_ENABLED is not set" \
  unset:NGINX_REAL_IP_ENABLED
expect_refused "NGINX_REAL_IP_ENABLED=true with NGINX_TRUSTED_PROXIES=none is refused" \
  "NGINX_REAL_IP_ENABLED is true, but NGINX_TRUSTED_PROXIES is none" \
  NGINX_REAL_IP_ENABLED=true NGINX_TRUSTED_PROXIES=None
# With plugins on, an entry that overlaps the plugins subnet (10.235.0.0/24 here) either way, as
# the subnet itself, inside it or holding it, is refused, naming the entry; the ranges just outside
# it are accepted. With plugins off nothing runs on that network, so it is not checked.
for trusted_proxies in 10.235.0.0/24 10.235.0.5 10.235.0.255 10.235.0.128/25 10.235.0.0/16 10.0.0.0/8 \
  "192.0.2.10, 10.235.0.7"; do
  expect_refused "NGINX_REAL_IP_ENABLED=true NGINX_TRUSTED_PROXIES=$(printf '%q' "$trusted_proxies") is refused: it overlaps PLUGINS_NETWORK_SUBNET" \
    "NGINX_TRUSTED_PROXIES holds '${trusted_proxies##* }', which overlaps PLUGINS_NETWORK_SUBNET (10.235.0.0/24)" \
    NGINX_REAL_IP_ENABLED=true PLUGINS_ENABLED=true "NGINX_TRUSTED_PROXIES=$trusted_proxies"
done
expect_valid "NGINX_REAL_IP_ENABLED=true with the ranges next to PLUGINS_NETWORK_SUBNET is accepted" \
  NGINX_REAL_IP_ENABLED=true PLUGINS_ENABLED=true \
  "NGINX_TRUSTED_PROXIES=10.234.255.255, 10.235.1.0, 10.234.255.0/24, 10.235.1.0/24, 10.236.0.0/16" || true
expect_valid "NGINX_REAL_IP_ENABLED=true with plugins off does not check PLUGINS_NETWORK_SUBNET" \
  NGINX_REAL_IP_ENABLED=true PLUGINS_ENABLED=false "NGINX_TRUSTED_PROXIES=10.0.0.0/8" || true

# DJANGO_SGI_WORKERS (19-render-django-upstream.envsh): django_app runs single-worker servers, each
# on its own port from DJANGO_PORT + 1 up (DJANGO_PORT is the one they share for direct callers).
# nginx balances requests across them with least_conn, and the long-lived connections in turn,
# never takes one out of the group after an error (max_fails=0) and keeps no idle connection to
# one (keepalive 0).
# $1 = upstream name; prints the directives of that upstream in the last render, one per line.
django_upstream_directives() {
  directives | awk -v name="$1" '$0 == "upstream " name " {" { inside = 1; next }
    inside && /^\}/ { exit }
    inside && NF { sub(/^[[:space:]]+/, ""); print }'
}
# $1 = description, $2 = the servers expected, joined by |; checks both Django upstreams.
expect_django_upstreams() {
  local requests streams
  requests=$(django_upstream_directives backend_server | paste -sd '|' -)
  streams=$(django_upstream_directives backend_stream_server | paste -sd '|' -)
  if [ "$requests" = "zone backend_server 64k;|least_conn;|keepalive 0;|$2" ] \
    && [ "$streams" = "zone backend_stream_server 64k;|keepalive 0;|$2" ]; then
    pass "$1"
  else
    fail "$1: backend_server [$requests], backend_stream_server [$streams]"
  fi
}
if expect_valid "DJANGO_SGI_WORKERS=1 is accepted"; then
  expect_django_upstreams "DJANGO_SGI_WORKERS=1 sends Django's requests to the one server's own port, DJANGO_PORT + 1" \
    "server django:8001 max_fails=0 resolve;"
  # Uvicorn closes idle connections after 5 s; a webhook POST sent on one as it closes is not retried.
  if django_upstream_directives webhook_server | grep -qx 'keepalive 0;'; then
    pass "nginx keeps no idle connection to the webhook service (keepalive 0)"
  else
    fail "webhook_server must set keepalive 0: [$(django_upstream_directives webhook_server | paste -sd '|' -)]"
  fi
fi
if expect_valid "DJANGO_SGI_WORKERS=3 is accepted" DJANGO_SGI_WORKERS=3 DJANGO_PORT=8100; then
  expect_django_upstreams "DJANGO_SGI_WORKERS=3 balances Django's requests across the three servers' own ports" \
    "server django:8101 max_fails=0 resolve;|server django:8102 max_fails=0 resolve;|server django:8103 max_fails=0 resolve;"
fi
if expect_valid "the highest ports are accepted" DJANGO_PORT=65532 DJANGO_SGI_WORKERS=3; then
  expect_django_upstreams "DJANGO_PORT=65532 with three servers ends at 65535" \
    "server django:65533 max_fails=0 resolve;|server django:65534 max_fails=0 resolve;|server django:65535 max_fails=0 resolve;"
fi
# Only the websockets and the session event stream take the round-robin upstream; every other
# location that reaches Django counts toward least_conn.
stream_locations=$(directives | awk '/^[[:space:]]*location / { location = $0 }
  /proxy_pass http:\/\/backend_stream_server/ { sub(/^[[:space:]]+/, "", location); print location }' \
  | LC_ALL=C sort | paste -sd '|' -)
if [ "$stream_locations" = "location ^~ /api/run-session/subscribe/ {|location ~ ^/ws/ {" ]; then
  pass "only /ws/ and /api/run-session/subscribe/ proxy to backend_stream_server"
else
  fail "the locations proxying to backend_stream_server are [$stream_locations]"
fi
# Values that would break or inject into the upstream block, or start more servers than exist.
for django_workers in "" " " 0 00 01 -1 1.5 "2 " "1; server evil:80" a 1000; do
  expect_refused "DJANGO_SGI_WORKERS=$(printf '%q' "$django_workers") is refused" \
    "ERROR: DJANGO_SGI_WORKERS='$django_workers'" "DJANGO_SGI_WORKERS=$django_workers"
done
expect_refused "an unset DJANGO_SGI_WORKERS is refused" \
  "environment variable DJANGO_SGI_WORKERS is not set" unset:DJANGO_SGI_WORKERS
for django_port in "" 0 08000 abc "8000;" 123456; do
  expect_refused "DJANGO_PORT=$(printf '%q' "$django_port") is refused" \
    "ERROR: DJANGO_PORT='$django_port'" "DJANGO_PORT=$django_port"
done
expect_refused "ports past 65535 are refused" \
  "needs ports past 65535" DJANGO_PORT=65533 DJANGO_SGI_WORKERS=3

# The NGINX_HSTS_ENABLED of a run of the loops below, $1 = CHAT_ENABLED, $2 = NGINX_SSL_MODE: over
# a loop's four runs each TLS mode gets both values. True with TLS in nginx, or ended by a load
# balancer in front of it (TLS off); false with TLS off, or on with an internal certificate.
hsts_for() {
  case "$1:$2" in
    false:on | true:off) echo true ;;
    *) echo false ;;
  esac
}

for chat_enabled in false true; do for ssl_mode in off on; do
  hsts_enabled=$(hsts_for "$chat_enabled" "$ssl_mode")
  flags="CHAT_ENABLED=$chat_enabled NGINX_SSL_MODE=$ssl_mode NGINX_HSTS_ENABLED=$hsts_enabled"
  if expect_valid "nginx -t: PLUGINS_ENABLED=false $flags" PLUGINS_ENABLED=false \
    NGINX_SSL_MODE=$ssl_mode CHAT_ENABLED=$chat_enabled NGINX_HSTS_ENABLED="$hsts_enabled"; then
    expect_hsts_rule "PLUGINS_ENABLED=false $flags: Strict-Transport-Security follows NGINX_HSTS_ENABLED" \
      "$hsts_enabled" false
    expect_only_django_cookies "PLUGINS_ENABLED=false $flags: only Django gets and sets cookies"
    expect_tunnel_listener "PLUGINS_ENABLED=false $flags: the tunnel listener on $tunnel_port is plain http and serves only /webhooks/ and /voice/" false
    expect_django_headers_blanked "PLUGINS_ENABLED=false $flags: no caller can send Django the internal listener's headers" 6
    expect_forwarded_proto_locations "PLUGINS_ENABLED=false $flags: every location that proxies the client's headers sends X-Forwarded-Proto \$forwarded_proto" 12
    leaked=""
    for text in plugin_identifier /srv/plugin-spa /api/admin/plugins/packages/ \
      /_epicstaff/plugin-upload-permission auth_request \
      /api/plugin-gateway/ /api/plugin-nodes/ plugins-fullchain.pem frame-ancestors\ \'self\'\ http \
      /_plugin_gateway_check X-Plugin-Gateway-Secret "listen 8081" "$gateway_secret" \
      '$http_x_epicstaff_on_behalf_of' \
      plugin_network_caller 10.235.0.0/24 /.well-known/epicstaff/callback \
      /usr/share/nginx/plugin-platform X-EpicStaff-Gateway-Deny @plugin_maintenance_page \
      maintenance.html plugin_maintenance /_plugin_development_page_check @plugin_development \
      plugin_spa_upstream plugin_spa_host '$plugin_development_listener' "listen 8082"; do
      if has_directive "$text"; then
        leaked="$leaked [$text]"
      fi
    done
    if [ -z "$leaked" ] && directives | grep -qE "frame-src 'self' *;"; then
      pass "PLUGINS_ENABLED=false $flags renders nothing plugin-related"
    else
      fail "PLUGINS_ENABLED=false $flags renders plugin directives:$leaked"
    fi
  fi

  if expect_valid "nginx -t: PLUGINS_ENABLED=true $flags" PLUGINS_ENABLED=true \
    NGINX_SSL_MODE=$ssl_mode CHAT_ENABLED=$chat_enabled NGINX_HSTS_ENABLED="$hsts_enabled"; then
    expect_hsts_rule "PLUGINS_ENABLED=true $flags: Strict-Transport-Security follows NGINX_HSTS_ENABLED on EpicStaff's server and the plugin hosts" \
      "$hsts_enabled" true
    expect_only_django_cookies "PLUGINS_ENABLED=true $flags: only Django gets and sets cookies"
    expect_tunnel_listener "PLUGINS_ENABLED=true $flags: the tunnel listener on $tunnel_port is plain http, serves only /webhooks/ and /voice/ and refuses the plugins subnet" true
    expect_plugin_hosts_cookie_free "PLUGINS_ENABLED=true $flags: the plugin hosts' proxied locations (the platform config, the host proof and /api/) pass no cookie either way, no Clear-Site-Data and no X-Frame-Options" 3
    expect_gateway_denies_marked "PLUGINS_ENABLED=true $flags: the gateway marks its own refusals"
    expected_tls="include /etc/nginx/conf.d/plugins-ssl-off.snippet;"
    if [ "$ssl_mode" = on ]; then
      expected_tls="ssl_certificate /etc/nginx/certs/plugins-fullchain.pem;"
    fi
    expect_directives "PLUGINS_ENABLED=true $flags renders the plugin routes" \
      'server_name "~^(?<plugin_identifier>[a-z][a-z0-9-]{0,30}[a-z0-9])\.plugins\.epicstaff\.test$";' \
      'server_name "~^(?!(?i:epicstaff\.test)$).+\.plugins\.epicstaff\.test$";' \
      'return 444;' \
      "frame-src 'self' https://*.plugins.epicstaff.test;" \
      "add_header Content-Security-Policy \"frame-ancestors 'self' https://epicstaff.test\" always;" \
      "location = /api/admin/plugins/packages/ {" \
      "auth_request /_epicstaff/plugin-upload-permission;" \
      "location = /_epicstaff/plugin-upload-permission {" \
      "proxy_pass_request_body off;" \
      "location = /api/admin/plugins/packages/upload-permission/ {" \
      "client_max_body_size 301m;" \
      "location ^~ /api/plugin-gateway/ {" \
      "location = /.well-known/epicstaff/instance {" \
      "proxy_pass http://backend_server/api/plugin-gateway/instance/;" \
      'proxy_set_header X-Plugin-Host-Challenge $plugin_host_challenge;' \
      "location ^~ /api/plugin-nodes/ {" \
      "$expected_tls"
    expect_directives "PLUGINS_ENABLED=true $flags serves the login callback pages" \
      'location = /.well-known/epicstaff/callback.html {' \
      'alias /usr/share/nginx/plugin-platform/callback.html;' \
      'location = /.well-known/epicstaff/silent-callback.html {' \
      'alias /usr/share/nginx/plugin-platform/silent-callback.html;' \
      'location = /.well-known/epicstaff/callback.js {' \
      'alias /usr/share/nginx/plugin-platform/callback.js;' \
      'default_type application/javascript;' \
      "add_header Content-Security-Policy \"$platform_page_policy\" always;" \
      'limit_except GET HEAD {'
    # The SPA paths answer with the maintenance page while the flag file exists; the named
    # location keeps the 503 (error_page without "=") and marks it as the gateway's.
    flag_test='if (-f /srv/plugin-spa/$plugin_identifier/maintenance) {'
    if [ "$(directives | grep -cF "$flag_test")" = 2 ]; then
      pass "PLUGINS_ENABLED=true $flags tests the maintenance flag twice (both SPA locations)"
    else
      fail "PLUGINS_ENABLED=true $flags tests the maintenance flag $(directives | grep -cF "$flag_test") time(s), not 2"
    fi
    for location in "= /index.html" "/"; do
      expect_location_directive "PLUGINS_ENABLED=true $flags: [$location] answers 503 while the flag exists" \
        "$location" "return 503"
      expect_location_directive "PLUGINS_ENABLED=true $flags: [$location] answers its 503 with the maintenance page" \
        "$location" "error_page 503 @plugin_maintenance_page"
    done
    for directive in \
      "add_header Content-Security-Policy \"frame-ancestors 'self' https://epicstaff.test\" always" \
      "add_header Content-Security-Policy \"$maintenance_page_policy\" always" \
      "add_header Cache-Control no-store always" \
      "add_header Retry-After 30 always" \
      "add_header X-EpicStaff-Gateway-Deny maintenance always" \
      "add_header X-Content-Type-Options nosniff always" \
      "default_type text/html" \
      "root /usr/share/nginx/plugin-platform" \
      "try_files /maintenance.html =503"; do
      expect_location_directive "PLUGINS_ENABLED=true $flags: the maintenance page has [$directive]" \
        "@plugin_maintenance_page" "$directive"
    done
    # Map entries are printed outside any server and location; each text is unique to its map.
    expect_location_directive "PLUGINS_ENABLED=true $flags: a maintenance refusal comes with Retry-After: 30" \
      "" "maintenance 30"
    expect_location_directive "PLUGINS_ENABLED=true $flags: a maintenance refusal is marked as such" \
      "" "maintenance maintenance"
    expect_location_directive "PLUGINS_ENABLED=true $flags: a maintenance refusal gets the plugin_maintenance JSON" \
      "@plugin_denied" "return 503 '$maintenance_body'"
    if has_directive open_file_cache; then
      fail "PLUGINS_ENABLED=true $flags sets open_file_cache: the maintenance flag would be seen late"
    else
      pass "PLUGINS_ENABLED=true $flags keeps no open_file_cache, so the maintenance flag counts at once"
    fi
    expect_directives "PLUGINS_ENABLED=true $flags refuses the plugins subnet on 80/443" \
      'geo $realip_remote_addr $plugin_network_caller {' \
      '10.235.0.0/24  1;' \
      'if ($plugin_network_caller) {'
    if [ "$(directives | grep -cF 'if ($plugin_network_caller) {')" = 3 ]; then
      pass "EpicStaff's server, the plugin hosts' server and the tunnel listener refuse the plugins subnet"
    else
      fail "the plugins subnet is refused by $(directives | grep -cF 'if ($plugin_network_caller) {') server(s), not 3"
    fi
    expect_directives "PLUGINS_ENABLED=true $flags renders the plugin gateway" \
      'client_max_body_size 20m;' \
      'set $plugin_normalized_path $uri;' \
      'auth_request /_plugin_gateway_check;' \
      'auth_request_set $plugin_upstream $upstream_http_x_plugin_upstream;' \
      'auth_request_set $plugin_deny $upstream_http_x_plugin_deny;' \
      'error_page 401 403 = @plugin_denied;' \
      'recursive_error_pages on;' \
      'proxy_pass http://$plugin_upstream;' \
      'proxy_set_header Connection $connection_upgrade;' \
      'proxy_set_header Cookie "";' \
      'proxy_set_header X-API-Key "";' \
      'proxy_set_header X_API_Key "";' \
      'error_page 500 = @plugin_unavailable;' \
      'proxy_set_header Authorization $plugin_authorization;' \
      'proxy_set_header X-EpicStaff-Plugin-Context $plugin_context;' \
      'proxy_set_header X_EpicStaff_Plugin_Context "";' \
      'proxy_set_header X-EpicStaff-Plugin_Context "";' \
      'proxy_ignore_headers X-Accel-Redirect;' \
      'proxy_hide_header Set-Cookie;' \
      'proxy_buffering off;' \
      'location = /_plugin_gateway_check {' \
      'proxy_pass_request_headers off;' \
      'proxy_set_header Host localhost;' \
      "proxy_set_header X-Plugin-Gateway-Secret \"$gateway_secret\";" \
      'proxy_set_header X-Original-Normalized-Path $plugin_normalized_path;' \
      'proxy_set_header X-Original-Transfer-Encoding $http_transfer_encoding;' \
      'location @plugin_denied {' \
      "return 401 '{\"status_code\":401,\"code\":\"login_required\""
    expect_directives "PLUGINS_ENABLED=true $flags renders the internal API listener" \
      'listen 8081;' \
      'location ^~ /api/auth/ {' \
      'location ^~ /api/admin/ {' \
      'proxy_set_header X-Organization-Id $http_x_organization_id;' \
      'proxy_set_header X-EpicStaff-On-Behalf-Of $http_x_epicstaff_on_behalf_of;' \
      "proxy_set_header X-Plugin-Network-Secret \"$gateway_secret\";" \
      'if ($plugin_network_caller = 0) {'
    expect_internal_headers "PLUGINS_ENABLED=true $flags: only the internal listener's /api/ sets the network secret (from the environment) and the on-behalf-of header, and no development listener header" false
    expect_django_headers_blanked "PLUGINS_ENABLED=true $flags: no caller of a public server can send Django the internal listener's headers" 8
    expect_forwarded_proto_locations "PLUGINS_ENABLED=true $flags: every location that proxies the client's headers sends X-Forwarded-Proto \$forwarded_proto" 15
    leaked=""
    for text in /_plugin_development_page_check @plugin_development plugin_spa_upstream \
      plugin_spa_host /api/plugin-gateway/development-spa/ "listen 8082" \
      "set \$plugin_development_listener 1"; do
      if has_directive "$text"; then
        leaked="$leaked [$text]"
      fi
    done
    if [ -z "$leaked" ]; then
      pass "PLUGINS_ENABLED=true PLUGINS_DEV_MODE=false $flags renders no page decision, no development server and nothing on 8082"
    else
      fail "PLUGINS_ENABLED=true PLUGINS_DEV_MODE=false $flags renders development directives:$leaked"
    fi
    # Both checks run as subrequests that carry the request's Content-Length but read no body;
    # a limit of their own would turn a larger request into a 500.
    expect_location_directive "PLUGINS_ENABLED=true $flags: the upload permission check applies no body limit" \
      "= /_epicstaff/plugin-upload-permission" "client_max_body_size 0"
    expect_location_directive "PLUGINS_ENABLED=true $flags: the gateway check applies no body limit" \
      "= /_plugin_gateway_check" "client_max_body_size 0"
  fi
done; done

# $1 = description, $2 = location, the rest = header names. Passes when that location of the last
# rendered configuration blanks every spelling of each header itself (it sets headers of its own,
# so it inherits none).
expect_location_blanks() {
  local description=$1 location=$2 name missing
  shift 2
  missing=$(for name in "$@"; do spellings_of "$name"; done \
    | flatten_configuration_lines_missing "$location")
  if [ -z "$missing" ]; then
    pass "$description"
  else
    fail "$description: [$location] does not blank$(printf ' %s' $missing)"
  fi
}
# Reads header spellings on standard input; prints those the location of the last rendered
# configuration does not set to "".
flatten_configuration_lines_missing() { # $1 = location
  flatten_configuration "$work_dir/out" > "$work_dir/flat"
  awk -F '\t' -v location="$1" '
    NR == FNR {
      split($3, word, " ")
      if ($2 == location && word[1] == "proxy_set_header" && (word[3] == "\"\"" || word[3] == "'"''"'"))
        blanked[tolower(word[2])] = 1
      next
    }
    !($1 in blanked) { print $1 }' "$work_dir/flat" -
}

# Plugin development mode on, with the .localhost names it needs, in every combination of chat
# and TLS: both SPA locations ask the page decision before serving a file (after the maintenance
# test), the development server's answer gets the platform's headers and none of its own cookies,
# framing rule or policy, and never a person's login, an API key or a plugin context, and the
# development API listener serves the internal listener's routes to callers off the plugins subnet.
# The development server's page and its unreachable answer follow NGINX_HSTS_ENABLED too.
for chat_enabled in false true; do for ssl_mode in off on; do
  hsts_enabled=$(hsts_for "$chat_enabled" "$ssl_mode")
  flags="CHAT_ENABLED=$chat_enabled NGINX_SSL_MODE=$ssl_mode NGINX_HSTS_ENABLED=$hsts_enabled PLUGINS_DEV_MODE=true"
  scheme=http
  if [ "$ssl_mode" = on ]; then
    scheme=https
  fi
  if expect_valid "nginx -t: PLUGINS_ENABLED=true $flags" PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true \
    NGINX_SSL_MODE=$ssl_mode CHAT_ENABLED=$chat_enabled NGINX_HSTS_ENABLED="$hsts_enabled" \
    "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.localhost" "DJANGO_FRONTEND_BASE_URL=$scheme://epicstaff.localhost" \
    "$loopback_marker"; then
    expect_hsts_rule "PLUGINS_ENABLED=true $flags: Strict-Transport-Security follows NGINX_HSTS_ENABLED on EpicStaff's server and the plugin hosts" \
      "$hsts_enabled" true
    expect_only_django_cookies "PLUGINS_ENABLED=true $flags: only Django gets and sets cookies"
    expect_tunnel_listener "PLUGINS_ENABLED=true $flags: the tunnel listener on $tunnel_port is plain http, serves only /webhooks/ and /voice/ and refuses the plugins subnet" true
    expect_plugin_hosts_cookie_free "PLUGINS_ENABLED=true $flags: the plugin hosts' proxied locations (the platform config, the host proof, /api/ and the development server's page) pass no cookie either way, no Clear-Site-Data and no X-Frame-Options" 4
    expect_gateway_denies_marked "PLUGINS_ENABLED=true $flags: the gateway marks its own refusals, and never the development server's page"
    expect_internal_headers "PLUGINS_ENABLED=true $flags: both listeners' /api/ set the network secret (from the environment) and the on-behalf-of header, and only the development listener says it is" true
    expect_django_headers_blanked "PLUGINS_ENABLED=true $flags: no caller of a public server can send Django the listeners' headers" 8
    expect_forwarded_proto_locations "PLUGINS_ENABLED=true $flags: every location that proxies the client's headers sends X-Forwarded-Proto \$forwarded_proto" 16
    # Counted in the flattened configuration: one snippet, included in both SPA locations.
    page_checks=$(flatten_configuration "$work_dir/out" \
      | awk -F '\t' '$3 == "auth_request /_plugin_development_page_check" { count++ } END { print count + 0 }')
    flag_test='if (-f /srv/plugin-spa/$plugin_identifier/maintenance) {'
    if [ "$page_checks" = 2 ] && [ "$(directives | grep -cF "$flag_test")" = 2 ]; then
      pass "PLUGINS_ENABLED=true $flags asks the page decision in both SPA locations, and still tests the maintenance flag in both"
    else
      fail "PLUGINS_ENABLED=true $flags asks the page decision $page_checks time(s) and tests the maintenance flag $(directives | grep -cF "$flag_test") time(s), not 2 each"
    fi
    for location in "= /index.html" "/"; do
      for directive in "auth_request /_plugin_development_page_check" \
        "auth_request_set \$plugin_spa_upstream \$upstream_http_x_plugin_spa_upstream" \
        "error_page 403 = @plugin_development_page" "error_page 500 = @plugin_development_unreachable" \
        "recursive_error_pages on" "error_page 503 @plugin_maintenance_page" "return 503"; do
        expect_location_directive "PLUGINS_ENABLED=true $flags: [$location] has [$directive]" "$location" "$directive"
      done
    done
    for directive in internal "client_max_body_size 0" \
      "proxy_pass http://backend_server/api/plugin-gateway/development-spa/" \
      "proxy_pass_request_headers off" "proxy_pass_request_body off" "proxy_method GET" \
      "proxy_set_header Host localhost" "proxy_set_header X-Plugin-Gateway-Secret \"$gateway_secret\"" \
      "proxy_set_header X-Plugin-Identifier \$plugin_identifier"; do
      expect_location_directive "PLUGINS_ENABLED=true $flags: the page decision has [$directive]" \
        "= /_plugin_development_page_check" "$directive"
    done
    for directive in "proxy_pass http://\$plugin_spa_upstream" "return 502" \
      "error_page 502 504 = @plugin_development_unreachable" "proxy_hide_header Set-Cookie" \
      "proxy_hide_header Clear-Site-Data" "proxy_hide_header X-Frame-Options" \
      "proxy_hide_header Content-Security-Policy" "proxy_hide_header X-EpicStaff-Gateway-Deny" \
      "proxy_ignore_headers X-Accel-Redirect" "proxy_set_header Host \$plugin_spa_host" \
      "proxy_set_header X-Forwarded-Host \$host" \
      "proxy_set_header Upgrade \$http_upgrade" "proxy_set_header Connection \$connection_upgrade" \
      "proxy_buffering off" "proxy_read_timeout 1h" \
      "add_header Content-Security-Policy \"frame-ancestors 'self' $scheme://epicstaff.localhost\" always" \
      "add_header X-Content-Type-Options nosniff always" "add_header Origin-Agent-Cluster \"?1\" always"; do
      expect_location_directive "PLUGINS_ENABLED=true $flags: the development server's page has [$directive]" \
        "@plugin_development_page" "$directive"
    done
    expect_location_blanks "PLUGINS_ENABLED=true $flags: the development server gets no cookie, login, API key or plugin context, in any spelling" \
      "@plugin_development_page" Cookie Authorization X-API-Key X-EpicStaff-Plugin-Context
    # Map entries are printed outside any server and location.
    expect_location_directive "PLUGINS_ENABLED=true $flags: the development server is asked for localhost and its own port" \
      "" '"~:(?<plugin_spa_port>[0-9]+)$" localhost:$plugin_spa_port'
    expect_location_directive "PLUGINS_ENABLED=true $flags: the development server is asked for localhost when the decision names no port" \
      "" "default localhost"
    for directive in "return 503 \"The development server for this plugin cannot be reached.\\n\"" \
      "default_type text/html" "add_header Cache-Control no-store always" \
      "add_header X-EpicStaff-Gateway-Deny unavailable always" \
      "add_header Content-Security-Policy \"frame-ancestors 'self' $scheme://epicstaff.localhost\" always"; do
      expect_location_directive "PLUGINS_ENABLED=true $flags: the unreachable answer has [$directive]" \
        "@plugin_development_unreachable" "$directive"
    done
    if [ "$(directives | grep -cF 'if ($plugin_network_caller) {')" = 4 ] && has_directive 'listen 8082;'; then
      pass "PLUGINS_ENABLED=true $flags renders the development API listener, and it refuses the plugins subnet like EpicStaff's server, the plugin hosts and the tunnel listener"
    else
      fail "PLUGINS_ENABLED=true $flags: $(directives | grep -cF 'if ($plugin_network_caller) {') server(s) refuse the plugins subnet, not 4, or nothing listens on 8082"
    fi
  fi
done; done

# The internal header check itself, on configurations broken on purpose: it must name each break.
if expect_valid "nginx -t: PLUGINS_ENABLED=true, for the internal header check's self-test" \
  PLUGINS_ENABLED=true; then
  # $1 = what was broken, $2 = text the problems must contain, $3 = the awk program that breaks
  # the `nginx -T` output: in_snippet is set for the lines of the file named by $4 (default: the
  # listeners' shared snippet), $5 = whether development mode is on in the configuration.
  expect_internal_header_break() {
    local problems file=${4:-plugins-api-listener} development=${5:-false}
    awk "/^# configuration file / { in_snippet = (\$0 ~ /$file\\.snippet:\$/) } $3" \
      "$work_dir/out" > "$work_dir/out-broken"
    problems=$(internal_header_problems "$work_dir/out-broken" "$development")
    case "$problems" in
      *"$2"*) pass "the internal header check finds $1" ;;
      *) fail "the internal header check, with $1, found [$(printf '%s\n' "$problems" | paste -sd ';' -)]" ;;
    esac
  }
  expect_internal_header_break "the secret taken from the caller" "not PLUGINS_GATEWAY_SECRET" \
    'in_snippet && /^ *proxy_set_header X-Plugin-Network-Secret / { print "    proxy_set_header X-Plugin-Network-Secret $http_x_plugin_network_secret;"; next } { print }'
  expect_internal_header_break "the secret missing" "X-Plugin-Network-Secret is set 0 times" \
    '!(in_snippet && /^ *proxy_set_header X-Plugin-Network-Secret /)'
  expect_internal_header_break "the on-behalf-of header missing" "X-EpicStaff-On-Behalf-Of is set 0 times" \
    '!(in_snippet && /^ *proxy_set_header X-EpicStaff-On-Behalf-Of /)'
  expect_internal_header_break "the caller's headers passed on" "passes the caller's headers on" \
    '!(in_snippet && /^ *proxy_pass_request_headers off;/)'
  expect_internal_header_break "the secret set in another location" "set outside the listeners' /api/" \
    '{ print } in_snippet && /^location \/ [{]/ { print "    proxy_set_header X-Plugin-Network-Secret \"x\";" }'
  expect_internal_header_break "the internal listener claiming to be the development one" \
    "\$plugin_development_listener is 1 on 8081" \
    'in_snippet && /^ *set \$plugin_development_listener / { print "    set $plugin_development_listener 1;"; next } { print }' \
    plugins-internal-api-true
fi

# The same check on a configuration with development mode on: the development listener's value
# and the header must never come from the caller, and nothing else may fill the variable.
if expect_valid "nginx -t: PLUGINS_DEV_MODE=true, for the internal header check's self-test" \
  PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.localhost" \
  DJANGO_FRONTEND_BASE_URL=http://epicstaff.localhost "$loopback_marker"; then
  expect_internal_header_break "the development listener's value taken from the caller" \
    "\$plugin_development_listener is \$http_x_plugin_development_listener on 8082" \
    'in_snippet && /^ *set \$plugin_development_listener / { print "    set $plugin_development_listener $http_x_plugin_development_listener;"; next } { print }' \
    plugins-development-api-true true
  expect_internal_header_break "the development header taken from the caller" \
    "X-Plugin-Development-Listener is \$http_x_plugin_development_listener in the 8082 listener's /api/" \
    'in_snippet && /^ *proxy_set_header X-Plugin-Development-Listener / { print "    proxy_set_header X-Plugin-Development-Listener $http_x_plugin_development_listener;"; next } { print }' \
    plugins-api-listener true
  expect_internal_header_break "the development header missing" "X-Plugin-Development-Listener is set 0 times" \
    '!(in_snippet && /^ *proxy_set_header X-Plugin-Development-Listener /)' plugins-api-listener true
  expect_internal_header_break "a map filling the development listener's value" \
    "\$plugin_development_listener named elsewhere" \
    '{ print } in_snippet && /^server [{]/ && !added { print "map $http_x_forwarded_for $plugin_development_listener { default 1; }"; added = 1 }' \
    plugins-development-api-true true
  expect_internal_header_break "the development header set on a plugin host" "set outside the listeners' /api/" \
    '{ print } in_snippet && /^location @plugin_development_page [{]/ { print "    proxy_set_header X-Plugin-Development-Listener 1;" }' \
    plugins-development-server-true true
  expect_internal_header_break "no development listener" "0 servers listen on 8082, not 1" \
    '!(in_snippet && /^ *listen 8082;/)' plugins-development-api-true true

  grep -vF 'X-EpicStaff-Gateway-Deny' "$work_dir/out" > "$work_dir/out-without-deny-header"
  found=$(gateway_deny_problems "$work_dir/out-without-deny-header")
  expected=$(printf '%s\n' "@plugin_denied: answers without X-EpicStaff-Gateway-Deny" \
    "@plugin_maintenance_page: answers without X-EpicStaff-Gateway-Deny" \
    "@plugin_request_too_large: answers without X-EpicStaff-Gateway-Deny" \
    "@plugin_unavailable: answers without X-EpicStaff-Gateway-Deny" \
    "@plugin_development_unreachable: answers without X-EpicStaff-Gateway-Deny" \
    "@plugin_development_page: passes a plugin's X-EpicStaff-Gateway-Deny on" \
    "^~ /api/: passes a plugin's X-EpicStaff-Gateway-Deny on" | LC_ALL=C sort)
  if [ "$found" = "$expected" ]; then
    pass "the gateway deny check finds every development location: the unreachable answer, and the development page that must hide the plugin's marker"
  else
    fail "the gateway deny check, development mode, with the header deleted, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
fi

if expect_valid "nginx -t: PLUGINS_ENABLED=true, for the Django header check's self-test" \
  PLUGINS_ENABLED=true; then

  # The Django header check itself: one spelling dropped from the snippet must show in every
  # location it checks, and one include dropped in exactly that location.
  checked=$(flatten_configuration "$work_dir/out" | awk -v spellings="$plugin_internal_header_spellings" \
    "$django_header_strip_check_program" | sed -n 's/^checked \([0-9]*\) .*/\1/p')
  awk '/^# configuration file / { in_snippet = ($0 ~ /strip-plugin-internal-headers\.snippet:$/) }
       !(in_snippet && /^proxy_set_header X_EpicStaff_On-Behalf_Of /)' "$work_dir/out" > "$work_dir/out-broken"
  found=$(django_header_problems "$work_dir/out-broken")
  if [ "$(printf '%s\n' "$found" | grep -c ' passes on: x_epicstaff_on-behalf_of$')" = "$checked" ]; then
    pass "the Django header check finds a spelling missing from the snippet in all $checked locations"
  else
    fail "the Django header check, with one spelling dropped, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
  awk '/^# configuration file / { in_default = ($0 ~ /\/default\.conf:$/) }
       in_default && !dropped && /include \/etc\/nginx\/conf\.d\/strip-plugin-internal-headers\.snippet;/ { dropped = 1; next }
       { print }' "$work_dir/out" > "$work_dir/out-broken"
  found=$(django_header_problems "$work_dir/out-broken")
  if [ "$(printf '%s\n' "$found" | grep -c .)" = 1 ] \
    && [ "$(printf '%s\n' "$found" | wc -w)" -ge 26 ]; then
    pass "the Django header check finds a location without the snippet ($(printf '%s' "$found" | cut -d: -f1))"
  else
    fail "the Django header check, with one include dropped, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
fi

# The check itself, on a configuration with chat and plugins on, from which rules are deleted:
#   - every Cookie, Set-Cookie and Clear-Site-Data rule: it must name exactly EpicStaff's own
#     non-Django locations, the chat snippet's included, and not the plugin host's /api/
#     (another server, which hides Set-Cookie and clears Cookie too);
#   - only the X-Frame-Options line of cookie-free-upstream.snippet: exactly the same locations
#     lose it, and Django's still inherit the server's (nginx's inheritance, modelled right).
# Update the list when a location that proxies anywhere but Django is added or removed.
non_django_locations=$(LC_ALL=C sort << 'LOCATIONS'
/ -> http://frontend_server
= /chat -> http://frontend_server
^~ /webhooks/ -> http://webhook_server
^~ /voice/ -> http://realtime_server
/voice/stream -> http://realtime_server
/realtime/ -> http://realtime_server
/chat/ -> $chat_upstream
/auditor/ -> $auditor_upstream
/media/avatars/ -> http://storage_server/epicstaff/system/avatars/
LOCATIONS
)
# $1 = a file of `nginx -T` output; prints the main server's violations, sorted.
sorted_violations() { main_server_violations "$1" | { grep -v '^checked ' || true; } | LC_ALL=C sort; }
# $@ = problems; prints them for every non-Django location, sorted like sorted_violations.
expected_violations() {
  local problem
  for problem in "$@"; do
    printf '%s\n' "$non_django_locations" | sed "s/\$/: $problem/"
  done | LC_ALL=C sort
}
if expect_valid "nginx -t: CHAT_ENABLED=true PLUGINS_ENABLED=true, for the cookie check's self-test" \
  CHAT_ENABLED=true PLUGINS_ENABLED=true; then
  grep -vF -e 'proxy_set_header Cookie "";' -e 'proxy_hide_header Set-Cookie;' \
    -e 'proxy_hide_header Clear-Site-Data;' "$work_dir/out" > "$work_dir/out-without-cookie-rules"
  found=$(sorted_violations "$work_dir/out-without-cookie-rules")
  if [ "$found" = "$(expected_violations "passes Set-Cookie through" "passes the browser's Cookie on" \
    "passes Clear-Site-Data through")" ]; then
    pass "the cookie check finds every location of EpicStaff's server that proxies elsewhere"
  else
    fail "the cookie check, with every cookie rule deleted, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
  awk '/^# configuration file / { in_snippet = ($0 ~ /cookie-free-upstream\.snippet:$/) }
       !(in_snippet && /proxy_hide_header X-Frame-Options;/)' "$work_dir/out" \
    > "$work_dir/out-without-snippet-frame-rule"
  found=$(sorted_violations "$work_dir/out-without-snippet-frame-rule")
  if [ "$found" = "$(expected_violations "passes X-Frame-Options through")" ]; then
    pass "the cookie check applies nginx's proxy_hide_header inheritance"
  else
    fail "the cookie check, without the snippet's X-Frame-Options rule, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
fi

# The plugin hosts' check itself, with development mode on (all four proxied locations):
#   - every Cookie, Set-Cookie and Clear-Site-Data rule deleted: it names exactly those four
#     locations, and not the Cookie of the platform config or the host proof (they pass no
#     request header on);
#   - only the Clear-Site-Data line of cookie-free-upstream.snippet deleted: all four pass an
#     upstream's Clear-Site-Data through, so each takes it from the snippet.
# Update the list when a location of the plugin hosts that proxies is added or removed.
plugin_hosts_locations=(
  '= /.well-known/epicstaff/config.json -> http://backend_server/api/plugin-public/$plugin_identifier/config/'
  '= /.well-known/epicstaff/instance -> http://backend_server/api/plugin-gateway/instance/'
  '^~ /api/ -> http://$plugin_upstream'
  '@plugin_development_page -> http://$plugin_spa_upstream'
)
if expect_valid "nginx -t: PLUGINS_DEV_MODE=true, for the plugin hosts' check's self-test" \
  PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.localhost" \
  DJANGO_FRONTEND_BASE_URL=http://epicstaff.localhost "$loopback_marker"; then
  grep -vF -e 'proxy_set_header Cookie "";' -e 'proxy_hide_header Set-Cookie;' \
    -e 'proxy_hide_header Clear-Site-Data;' "$work_dir/out" > "$work_dir/out-without-cookie-rules"
  found=$(plugin_hosts_violations "$work_dir/out-without-cookie-rules")
  expected=$(for location in "${plugin_hosts_locations[@]}"; do
    printf '%s\n' "$location: passes Set-Cookie through" "$location: passes Clear-Site-Data through"
    # The platform config passes no request header on, so no Cookie either.
    if [ "${location#= /.well-known/}" = "$location" ]; then
      printf '%s\n' "$location: passes the browser's Cookie on"
    fi
  done | LC_ALL=C sort)
  if [ "$found" = "$expected" ]; then
    pass "the plugin hosts' check finds every location of the plugin hosts that proxies"
  else
    fail "the plugin hosts' check, with every cookie rule deleted, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
  awk '/^# configuration file / { in_snippet = ($0 ~ /cookie-free-upstream\.snippet:$/) }
       !(in_snippet && /proxy_hide_header Clear-Site-Data;/)' "$work_dir/out" \
    > "$work_dir/out-without-snippet-clear-site-data"
  found=$(plugin_hosts_violations "$work_dir/out-without-snippet-clear-site-data")
  expected=$(printf '%s: passes Clear-Site-Data through\n' "${plugin_hosts_locations[@]}" | LC_ALL=C sort)
  if [ "$found" = "$expected" ]; then
    pass "every proxied location of the plugin hosts hides Clear-Site-Data through cookie-free-upstream.snippet"
  else
    fail "the plugin hosts' check, without the snippet's Clear-Site-Data rule, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
fi

# The gateway deny check itself: with every X-EpicStaff-Gateway-Deny line deleted it must name
# exactly the four locations that answer for the gateway, and /api/.
if expect_valid "nginx -t: PLUGINS_ENABLED=true, for the gateway deny check's self-test" \
  PLUGINS_ENABLED=true; then
  grep -vF 'X-EpicStaff-Gateway-Deny' "$work_dir/out" > "$work_dir/out-without-deny-header"
  found=$(gateway_deny_problems "$work_dir/out-without-deny-header")
  expected=$(printf '%s\n' "@plugin_denied: answers without X-EpicStaff-Gateway-Deny" \
    "@plugin_maintenance_page: answers without X-EpicStaff-Gateway-Deny" \
    "@plugin_request_too_large: answers without X-EpicStaff-Gateway-Deny" \
    "@plugin_unavailable: answers without X-EpicStaff-Gateway-Deny" \
    "^~ /api/: passes a plugin's X-EpicStaff-Gateway-Deny on" | LC_ALL=C sort)
  if [ "$found" = "$expected" ]; then
    pass "the gateway deny check finds every location that answers for the gateway"
  else
    fail "the gateway deny check, with the header deleted, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
fi

# The HSTS check itself, with development mode on (every location of the plugin hosts), from
# configurations broken on purpose:
#   - the include deleted from plugins-security-headers.snippet: it names every location of the
#     plugin hosts' server, the server level among them, and none of EpicStaff's;
#   - an add_header of its own in one location of EpicStaff's server, which then inherits none of
#     the server's: it names exactly that location (nginx's inheritance, modelled right).
if expect_valid "nginx -t: PLUGINS_DEV_MODE=true NGINX_HSTS_ENABLED=true, for the HSTS check's self-test" \
  PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true NGINX_HSTS_ENABLED=true \
  "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.localhost" DJANGO_FRONTEND_BASE_URL=http://epicstaff.localhost \
  "$loopback_marker"; then
  hsts_problems "$work_dir/out" true > /dev/null
  plugin_locations=$(awk -v enabled=true "$hsts_check_program" "$work_dir/flat" "$work_dir/flat" \
    | sed -n 's/^checked [0-9]* //p')
  awk '/^# configuration file / { in_snippet = ($0 ~ /plugins-security-headers\.snippet:$/) }
       !(in_snippet && /^include \/etc\/nginx\/conf\.d\/hsts-true\.snippet;/)' "$work_dir/out" \
    > "$work_dir/out-broken"
  found=$(hsts_problems "$work_dir/out-broken" true)
  named=$(printf '%s\n' "$found" | grep -c "^the plugin hosts' server \[.*\]: sends Strict-Transport-Security 0 times" || true)
  if [ "$plugin_locations" -gt 10 ] && [ "$named" = "$plugin_locations" ] \
    && [ "$(printf '%s\n' "$found" | grep -c .)" = "$plugin_locations" ] \
    && printf '%s\n' "$found" | grep -qF "the plugin hosts' server [server level]"; then
    pass "the HSTS check finds every location of the plugin hosts without the header ($plugin_locations)"
  else
    fail "the HSTS check, without the plugin hosts' include, found [$(printf '%s\n' "$found" | paste -sd ';' -)] of $plugin_locations locations"
  fi
  awk '/^# configuration file / { in_default = ($0 ~ /\/default\.conf:$/) }
       { print }
       in_default && /^    location \/static\/ [{]/ { print "        add_header X-Check-Inheritance 1 always;" }' \
    "$work_dir/out" > "$work_dir/out-broken"
  found=$(hsts_problems "$work_dir/out-broken" true)
  if [ "$found" = "EpicStaff's server [/static/]: sends Strict-Transport-Security 0 times, not once" ]; then
    pass "the HSTS check applies nginx's add_header inheritance"
  else
    fail "the HSTS check, with an add_header of its own in /static/, found [$(printf '%s\n' "$found" | paste -sd ';' -)]"
  fi
fi

# The maintenance page as committed: static, so it runs nothing and loads nothing from anywhere
# (its policy allows only inline style), reloads itself, and says what is happening.
maintenance_page="$platform_dir/maintenance.html"
if [ ! -f "$maintenance_page" ]; then
  fail "$maintenance_page is missing: the plugin hosts have no maintenance page to serve"
else
  loads=$(grep -noiE '<script|<link|<img|<iframe|<object|<embed|<form|src=|href=|url\(|@import|[[:space:]]on[a-z]+=' \
    "$maintenance_page" | paste -sd ' ' - || true)
  if [ -z "$loads" ]; then
    pass "the maintenance page has no script, link, image, frame, form or handler"
  else
    fail "the maintenance page runs or loads something: $loads"
  fi
  if grep -qF '<meta http-equiv="refresh" content="30">' "$maintenance_page" \
    && grep -qF 'This plugin is being updated.' "$maintenance_page" \
    && grep -qF 'It will be back in a few minutes. This page reloads by itself.' "$maintenance_page" \
    && grep -qF '@media (prefers-color-scheme: dark)' "$maintenance_page"; then
    pass "the maintenance page reloads every 30 s, says so, and follows the colour scheme"
  else
    fail "the maintenance page lacks its refresh, its text or its dark colours"
  fi
fi

# The flag is read like every other boolean in the stack (env_bool).
if expect_valid "PLUGINS_ENABLED=Yes is accepted" PLUGINS_ENABLED=Yes; then
  expect_directives "PLUGINS_ENABLED=Yes is read as true" "root /srv/plugin-spa/\$plugin_identifier/current;"
fi
expect_refused "PLUGINS_ENABLED=maybe is refused" "PLUGINS_ENABLED='maybe' is not a boolean" \
  PLUGINS_ENABLED=maybe

# PLUGINS_DEV_MODE: read like every other boolean, only with plugins on, and refused on any
# deployment whose plugin hosts or EpicStaff host are not .localhost names.
local_names=("PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.localhost" DJANGO_FRONTEND_BASE_URL=http://epicstaff.localhost)
if expect_valid "PLUGINS_DEV_MODE=Yes is accepted with .localhost names" PLUGINS_ENABLED=true \
  PLUGINS_DEV_MODE=Yes "${local_names[@]}" "$loopback_marker"; then
  expect_directives "PLUGINS_DEV_MODE=Yes is read as true" "listen 8082;"
fi
expect_refused "PLUGINS_DEV_MODE=maybe is refused" "PLUGINS_DEV_MODE='maybe' is not a boolean" \
  PLUGINS_ENABLED=true PLUGINS_DEV_MODE=maybe "${local_names[@]}"
expect_refused "an unset PLUGINS_DEV_MODE is refused with plugins on" \
  "environment variable PLUGINS_DEV_MODE is not set" PLUGINS_ENABLED=true unset:PLUGINS_DEV_MODE
if expect_valid "PLUGINS_ENABLED=false ignores PLUGINS_DEV_MODE=maybe" PLUGINS_ENABLED=false \
  PLUGINS_DEV_MODE=maybe; then
  if has_directive 'listen 8082'; then
    fail "PLUGINS_ENABLED=false renders the development API listener"
  fi
fi
expect_valid "PLUGINS_ENABLED=false ignores an unset PLUGINS_DEV_MODE" PLUGINS_ENABLED=false \
  unset:PLUGINS_DEV_MODE || :
expect_valid "PLUGINS_ENABLED=false ignores PLUGINS_DEV_MODE=true on names that are not .localhost" \
  PLUGINS_ENABLED=false PLUGINS_DEV_MODE=true || :
development_refusal="plugin development mode is only for a deployment on your own machine"
for names in "{id}.plugins.epicstaff.test http://epicstaff.localhost" \
  "{id}.plugins.epicstaff.localhost https://epicstaff.example.com" \
  "{id}.plugins.epicstaff.localhost https://epicstaff.localhost.example.com" \
  "{id}.plugins.epicstaff.localhost http://xlocalhost" "{id}.plugins.localhost.example.com https://epicstaff.test" \
  "{id}.plugins.epicstaff.test https://epicstaff.test" "{id}-localhost.epicstaff.test http://epicstaff.localhost"; do
  read -r host_template frontend_url <<< "$names"
  expect_refused "PLUGINS_DEV_MODE=true with PLUGINS_HOST_TEMPLATE=$host_template and DJANGO_FRONTEND_BASE_URL=$frontend_url is refused" \
    "$development_refusal" PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true \
    "PLUGINS_HOST_TEMPLATE=$host_template" "DJANGO_FRONTEND_BASE_URL=$frontend_url" "$loopback_marker"
done
expect_valid "PLUGINS_DEV_MODE=true with a flat template under EpicStaff's .localhost host is accepted" \
  PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true "PLUGINS_HOST_TEMPLATE={id}-app.epicstaff.localhost" \
  DJANGO_FRONTEND_BASE_URL=http://epicstaff.localhost "$loopback_marker" || :
for frontend_url in http://localhost:4200 http://EpicStaff.LocalHost https://epicstaff.localhost:8443/; do
  expect_valid "PLUGINS_DEV_MODE=true with DJANGO_FRONTEND_BASE_URL=$frontend_url is accepted" \
    PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.localhost" \
    "DJANGO_FRONTEND_BASE_URL=$frontend_url" "$loopback_marker" || :
done

# PLUGINS_DEV_LOOPBACK_ONLY, which only src/docker-compose.plugins-dev.yaml sets: development mode
# is refused without it, as Django refuses it, since without that file 80 and 443 are open on
# every interface. Read like every other boolean; absent means false.
loopback_refusal="Start EpicStaff with -f src/docker-compose.plugins-dev.yaml after -f src/docker-compose.yaml"
expect_refused "PLUGINS_DEV_MODE=true without PLUGINS_DEV_LOOPBACK_ONLY (no development compose file) is refused" \
  "$loopback_refusal" PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true "${local_names[@]}"
expect_refused "PLUGINS_DEV_MODE=true with PLUGINS_DEV_LOOPBACK_ONLY=false is refused" \
  "$loopback_refusal" PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true "${local_names[@]}" PLUGINS_DEV_LOOPBACK_ONLY=false
expect_refused "PLUGINS_DEV_LOOPBACK_ONLY=maybe is refused" "PLUGINS_DEV_LOOPBACK_ONLY='maybe' is not a boolean" \
  PLUGINS_ENABLED=true PLUGINS_DEV_MODE=true "${local_names[@]}" PLUGINS_DEV_LOOPBACK_ONLY=maybe
if expect_valid "PLUGINS_DEV_MODE=false with the development compose file's marker is accepted" \
  PLUGINS_ENABLED=true PLUGINS_DEV_MODE=false "${local_names[@]}" "$loopback_marker"; then
  if has_directive 'listen 8082'; then
    fail "PLUGINS_DEV_MODE=false with the marker renders the development API listener"
  fi
fi
# The compose files as committed: the development one sets the marker to "true" on both services
# that check it, and the main one never names it, so .env cannot reach either container with it.
dev_compose_file="$nginx_dir/../docker-compose.plugins-dev.yaml"
marked_services=$(awk '/^  [A-Za-z0-9_-]+:$/ { service = substr($1, 1, length($1) - 1) }
  /^      PLUGINS_DEV_LOOPBACK_ONLY: "true"$/ { print service }' "$dev_compose_file" \
  | LC_ALL=C sort | paste -sd ' ' -)
if [ "$marked_services" != "django_app epicstaff-nginx" ]; then
  fail "docker-compose.plugins-dev.yaml sets PLUGINS_DEV_LOOPBACK_ONLY: \"true\" for [$marked_services], not django_app and epicstaff-nginx"
elif grep -v '^[[:space:]]*#' "$compose_file" | grep -q PLUGINS_DEV_LOOPBACK_ONLY; then
  fail "docker-compose.yaml names PLUGINS_DEV_LOOPBACK_ONLY: only docker-compose.plugins-dev.yaml may set it"
else
  pass "only docker-compose.plugins-dev.yaml sets PLUGINS_DEV_LOOPBACK_ONLY, to true, for django_app and epicstaff-nginx"
fi

# With the flag off the plugin values are never read, so they cannot stop nginx.
expect_valid "PLUGINS_ENABLED=false ignores malformed plugin values" PLUGINS_ENABLED=false \
  "PLUGINS_HOST_TEMPLATE=bad;value" DJANGO_FRONTEND_BASE_URL=none PLUGINS_MAX_PACKAGE_MB=many \
  PLUGINS_MAX_REQUEST_BODY_MB=lots PLUGINS_GATEWAY_SECRET=none "PLUGINS_NETWORK_SUBNET=any; allow all" || :

# The template rules: the cases django_app's plugins.E002 and envtool's wizard share
# (src/shared/plugin_host_template_cases.txt, `accept <template>` or `refuse <rule> <template>`).
host_template_cases=()
while read -r verdict case_rest; do
  case "$verdict" in accept | refuse) ;; *) continue ;; esac
  host_template_cases+=("$verdict ${case_rest##* }")
done < "$nginx_dir/../shared/plugin_host_template_cases.txt"
if [ "${#host_template_cases[@]}" -lt 10 ]; then
  fail "the shared PLUGINS_HOST_TEMPLATE cases were not read (${#host_template_cases[@]} found)"
fi
for host_template_case in "${host_template_cases[@]}"; do
  verdict=${host_template_case%% *}
  host_template=${host_template_case#* }
  [ "$host_template" = "<empty>" ] && host_template=
  if [ "$verdict" = accept ]; then
    expect_valid "PLUGINS_HOST_TEMPLATE=$(printf '%q' "$host_template") is accepted" \
      PLUGINS_ENABLED=true "PLUGINS_HOST_TEMPLATE=$host_template" || :
  else
    expect_refused "PLUGINS_HOST_TEMPLATE=$(printf '%q' "$host_template") is refused" \
      "ERROR: PLUGINS_HOST_TEMPLATE=" PLUGINS_ENABLED=true "PLUGINS_HOST_TEMPLATE=$host_template"
  fi
done
# Values that would break or inject into the rendered configuration, and the case and trailing
# dot the wizard normalises but nginx takes as written.
for host_template in "{id}.plugins.epicstaff.test;" "{id}.plugins.epicstaff.test\"" \
  "{id}.plugins.epicstaff.test"$'\n'"x.y" "{id}.plugins.epicstaff.test add_header X 1" \
  "{id}.Plugins.Epicstaff.test" "{ID}.epicstaff.test" "{id}.epicstaff.test."; do
  expect_refused "PLUGINS_HOST_TEMPLATE=$(printf '%q' "$host_template") is refused" "ERROR: PLUGINS_HOST_TEMPLATE=" \
    PLUGINS_ENABLED=true "PLUGINS_HOST_TEMPLATE=$host_template"
done
for frontend_url in "https://epicstaff.test\" always; add_header X-Injected 1; #" \
  epicstaff.test "ftp://epicstaff.test" "https://user@epicstaff.test" "https://" \
  "https://[::1]" "https://epicstaff.test:8443:1"; do
  expect_refused "DJANGO_FRONTEND_BASE_URL=$(printf '%q' "$frontend_url") is refused" \
    "ERROR: DJANGO_FRONTEND_BASE_URL=" PLUGINS_ENABLED=true "DJANGO_FRONTEND_BASE_URL=$frontend_url"
done
# Django's start-up check refuses anything after the origin but a trailing "/"; so does nginx.
for frontend_url in "https://epicstaff.test/app" "https://epicstaff.test/app/" \
  "https://epicstaff.test//" "https://epicstaff.test/?next=/x" "https://epicstaff.test?next=/x" \
  "https://epicstaff.test#top" "http://epicstaff.localhost:8080/epicstaff/"; do
  expect_refused "DJANGO_FRONTEND_BASE_URL=$(printf '%q' "$frontend_url") is refused for its path" \
    "has a path, query or fragment" PLUGINS_ENABLED=true "DJANGO_FRONTEND_BASE_URL=$frontend_url"
done
expect_valid "PLUGINS_ENABLED=false ignores a path in DJANGO_FRONTEND_BASE_URL" PLUGINS_ENABLED=false \
  "DJANGO_FRONTEND_BASE_URL=http://localhost:4200/app/" || :
for body_megabytes in 0 20MB "" 020 -1; do
  expect_refused "PLUGINS_MAX_REQUEST_BODY_MB=$(printf '%q' "$body_megabytes") is refused" \
    "ERROR: PLUGINS_MAX_REQUEST_BODY_MB=" PLUGINS_ENABLED=true "PLUGINS_MAX_REQUEST_BODY_MB=$body_megabytes"
done
for secret in none None "" "short-secret" "${gateway_secret}\"; add_header X 1; #" \
  "${gateway_secret}\$host" "${gateway_secret} space" "${gateway_secret}"$'\n'"x"; do
  expect_refused "PLUGINS_GATEWAY_SECRET of the shape $(printf '%q' "${secret//[0-9a-f]/h}") is refused" \
    "ERROR: PLUGINS_GATEWAY_SECRET" PLUGINS_ENABLED=true "PLUGINS_GATEWAY_SECRET=$secret"
  # Its first 12 characters are enough to show it, and cannot hold a newline here.
  if [ "${#secret}" -ge 12 ] && grep -qF -- "${secret:0:12}" "$work_dir/err"; then
    fail "the refused PLUGINS_GATEWAY_SECRET $(printf '%q' "${secret//[0-9a-f]/h}") is echoed"
  fi
done
# Rendered into allow, deny and geo: anything but a plain IPv4 CIDR could add a directive or
# widen the rule.
for subnet in "" none 10.235.0.0 "10.235.0.0/24; allow all" "10.235.0.0/24 10.0.0.0/8" \
  "fd00:235::/64" "all" "10.235.0.0/24"$'\n'"allow all;" "10.235.0.0/24;"; do
  expect_refused "PLUGINS_NETWORK_SUBNET=$(printf '%q' "$subnet") is refused" \
    "ERROR: PLUGINS_NETWORK_SUBNET=" PLUGINS_ENABLED=true "PLUGINS_NETWORK_SUBNET=$subnet"
done
for package_megabytes in 0 300MB "" 030 -1; do
  expect_refused "PLUGINS_MAX_PACKAGE_MB=$(printf '%q' "$package_megabytes") is refused" \
    "ERROR: PLUGINS_MAX_PACKAGE_MB=" PLUGINS_ENABLED=true "PLUGINS_MAX_PACKAGE_MB=$package_megabytes"
done

# EpicStaff's origin: the scheme is accepted in any case and written in lower case, an explicit
# port is kept and a default one is not, a trailing "/" is dropped, and the plugin hosts'
# frame-src takes the same scheme and port.
if expect_valid "a base URL with an explicit port is accepted" PLUGINS_ENABLED=true \
  "DJANGO_FRONTEND_BASE_URL=HTTPS://EpicStaff.test:8443"; then
  expect_directives "EpicStaff's origin keeps an explicit port and lower-cases the scheme" \
    "frame-ancestors 'self' https://EpicStaff.test:8443\" always;" \
    "frame-src 'self' https://*.plugins.epicstaff.test:8443;"
fi
if expect_valid "a base URL with a trailing / is accepted" PLUGINS_ENABLED=true \
  "DJANGO_FRONTEND_BASE_URL=https://epicstaff.test/"; then
  expect_directives "the trailing / is dropped" \
    "frame-ancestors 'self' https://epicstaff.test\" always;" \
    "frame-src 'self' https://*.plugins.epicstaff.test;"
fi
if expect_valid "a base URL with the default https port is accepted" PLUGINS_ENABLED=true \
  "DJANGO_FRONTEND_BASE_URL=https://epicstaff.test:443/"; then
  expect_directives "the default https port is dropped" \
    "frame-ancestors 'self' https://epicstaff.test\" always;" \
    "frame-src 'self' https://*.plugins.epicstaff.test;"
fi
if expect_valid "the local development values are accepted" PLUGINS_ENABLED=true \
  "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.localhost" "DJANGO_FRONTEND_BASE_URL=http://epicstaff.localhost:80"; then
  expect_directives "plain http keeps its scheme and drops the default port" \
    "frame-ancestors 'self' http://epicstaff.localhost\" always;" \
    "frame-src 'self' http://*.plugins.epicstaff.localhost;" \
    '\.plugins\.epicstaff\.localhost$";'
fi
# A flat template: the plugin hosts beside EpicStaff under its own host, told apart by a suffix,
# and a prefixed one. frame-src names the whole parent (CSP has no affixes); EpicStaff's host and
# the plain host names of NGINX_SERVER_NAME, in any case and each once, are the names under the
# parent the closing server leaves alone (not `_`, wildcard or regex names).
if expect_valid "a flat template under EpicStaff's own host is accepted" PLUGINS_ENABLED=true \
  "PLUGINS_HOST_TEMPLATE={id}-app.epicstaff.localhost" DJANGO_FRONTEND_BASE_URL=http://EpicStaff.localhost; then
  expect_directives "a flat template renders its suffix, its parent and EpicStaff's host" \
    'server_name "~^(?<plugin_identifier>[a-z][a-z0-9-]{0,30}[a-z0-9])-app\.epicstaff\.localhost$";' \
    'server_name "~^(?!(?i:EpicStaff\.localhost|epicstaff\.test)$).+\.epicstaff\.localhost$";' \
    "frame-src 'self' http://*.epicstaff.localhost;"
fi
if expect_valid "a prefixed template beside EpicStaff is accepted" PLUGINS_ENABLED=true NGINX_SSL_MODE=on \
  "PLUGINS_HOST_TEMPLATE=app-{id}.epicstaff.test" DJANGO_FRONTEND_BASE_URL=https://staff.epicstaff.test:8443 \
  "NGINX_SERVER_NAME=STAFF.epicstaff.test alias.epicstaff.test _ *.wild.epicstaff.test ~^re\.epicstaff\.test$"; then
  expect_directives "a prefixed template renders its prefix, its parent and EpicStaff's host" \
    'server_name "~^app-(?<plugin_identifier>[a-z][a-z0-9-]{0,30}[a-z0-9])\.epicstaff\.test$";' \
    'server_name "~^(?!(?i:staff\.epicstaff\.test|alias\.epicstaff\.test)$).+\.epicstaff\.test$";' \
    "frame-src 'self' https://*.epicstaff.test:8443;"
fi

# The package upload route, live: nginx running, curl inside its container, and a stub of Django
# on 127.0.0.1:8000 (one more nginx server, whose access log records every request that reaches
# "Django"). The stub's permission check answers 204 for "Bearer superadmin", 403 for
# "Bearer org-admin" or any API key, and 401 otherwise.
#   - Refused callers get a JSON 401 or 403 and their upload never reaches Django; the
#     permission check reaches it without a body. (nginx itself still reads and drops the rest
#     of a refused body in memory, as it does for every response it ends early.)
#   - A SuperAdmin's package of exactly PLUGINS_MAX_PACKAGE_MB, with its multipart framing,
#     reaches Django; a body more than one MiB above the cap gets nginx's 413.
#   - Neither the internal location nor Django's permission path answers from outside.
# The stub also records the headers that reach it on /api/plugin-runtime/ and /api/plugin-nodes/
# (/tmp/stub-headers.log), to check what the internal API listener sends Django on the routes of
# plugin backends and of the node, and that EpicStaff's own server passes none of them on.
cat > "$work_dir/stub-django.conf" <<'STUB'
log_format stub_django '$request_method $uri $request_length';
log_format stub_headers 'secret=[$http_x_plugin_network_secret] on_behalf_of=[$http_x_epicstaff_on_behalf_of] development=[$http_x_plugin_development_listener] authorization=[$http_authorization] organization=[$http_x_organization_id]';
log_format stub_instance 'host=[$http_host] gateway_secret=[$http_x_plugin_gateway_secret] identifier=[$http_x_plugin_identifier] challenge=[$http_x_plugin_host_challenge] cookie=[$http_cookie] authorization=[$http_authorization] args=[$args]';
server {
    listen 127.0.0.1:8000;
    access_log /tmp/stub-django.log stub_django;
    client_max_body_size 0;
    location ^~ /api/plugin-runtime/ {
        access_log /tmp/stub-headers.log stub_headers;
        default_type application/json;
        return 200 '{"stub":"plugin runtime"}';
    }
    location ^~ /api/plugin-nodes/ {
        access_log /tmp/stub-django.log stub_django;
        access_log /tmp/stub-headers.log stub_headers;
        default_type application/json;
        return 200 '{"stub":"plugin node API"}';
    }
    location = /api/admin/plugins/packages/upload-permission/ {
        if ($http_x_api_key) { return 403; }
        if ($http_authorization = "Bearer superadmin") { return 204; }
        if ($http_authorization = "Bearer org-admin") { return 403; }
        return 401;
    }
    location = /api/admin/plugins/packages/ {
        return 201 '{"stub":"the upload reached Django"}';
    }
    location = /api/plugin-gateway/instance/ {
        access_log /tmp/stub-django.log stub_django;
        access_log /tmp/stub-instance.log stub_instance;
        default_type application/json;
        return 200 '{"proof":"stub"}';
    }
}
STUB
set_docker_arguments PLUGINS_ENABLED=true PLUGINS_MAX_PACKAGE_MB=1 DJANGO_HOST=127.0.0.1 DJANGO_PORT=$live_django_port
live_container=$(docker run -d "${docker_arguments[@]}" \
  -v "$work_dir/stub-django.conf:/etc/nginx/conf.d/zz-stub-django.conf:ro" "$image")
live() { docker exec "$live_container" "$@"; }
# Prints the status code of an upload with the extra curl arguments.
upload() {
  live sh -c 'curl -s -o /tmp/response -w "%{http_code}" -H "Host: epicstaff.test" \
    "$@" http://127.0.0.1/api/admin/plugins/packages/' upload "$@" || true
}
reached_django() { live grep -q "^$1" /tmp/stub-django.log; }
# Port 8081 has two servers (default.conf.template): the health server on 127.0.0.1, which the
# stack's healthcheck asks, and, with plugins on, the internal API listener on every other address
# of the container, as plugin backends reach it on plugins-network. nginx picks the server by the
# address a connection arrives on, so curl in this container reaches the listener on another
# loopback address (from 127.0.0.1, so still a caller on the plugins subnet when that is 127.0.0.0/8).
internal_listener=http://127.0.0.2:8081
# $1 = how the running container was started. Passes when /nginx-health on 127.0.0.1:8081 answers
# 204 and the stack's own healthcheck command, as src/docker-compose.yaml runs it, succeeds.
expect_health_server() {
  local status
  status=$(live curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8081/nginx-health || true)
  if [ "$status" = 204 ] && [ -n "$stack_healthcheck" ] && live sh -c "$stack_healthcheck" > /dev/null 2>&1; then
    pass "$1: /nginx-health on 127.0.0.1:8081 answers 204, and the stack's healthcheck passes"
  else
    fail "$1: /nginx-health on 127.0.0.1:8081 answered $status, or the stack's healthcheck [$stack_healthcheck] failed"
  fi
}
for _ in $(seq 50); do
  if live curl -s -o /dev/null http://127.0.0.1:8000/ 2> /dev/null; then break; fi
  sleep 0.1
done
live sh -c 'head -c 1048576 /dev/urandom > /tmp/package-at-cap && head -c 2621440 /dev/urandom > /tmp/too-large'

refused_upload() { # $1 = description, $2 = expected status, $3 = expected code; the rest = curl arguments
  local description=$1 expected=$2 code=$3 status
  shift 3
  live sh -c ': > /tmp/stub-django.log'
  status=$(upload "$@" -F file=@/tmp/package-at-cap)
  if [ "$status" != "$expected" ]; then
    fail "$description: expected $expected, got $status"
  elif ! live grep -q "\"code\":\"$code\"" /tmp/response; then
    fail "$description: the answer is not the JSON envelope with code $code"
  elif reached_django "POST /api/admin/plugins/packages/ "; then
    fail "$description: the upload reached Django"
  elif ! live awk '$1 == "GET" && $2 == "/api/admin/plugins/packages/upload-permission/" && $3 < 4096 { found = 1 }
                   END { exit !found }' /tmp/stub-django.log; then
    fail "$description: Django's permission check was not asked, or was sent a body"
  else
    pass "$description"
  fi
}
refused_upload "an upload without credentials gets a JSON 401 and its body never reaches Django" 401 not_authenticated
refused_upload "an upload with a made-up bearer token gets a JSON 401 and its body never reaches Django" 401 \
  not_authenticated -H 'Authorization: Bearer x'
refused_upload "an upload by someone who is not a SuperAdmin gets a JSON 403 and its body never reaches Django" \
  403 permission_denied -H 'Authorization: Bearer org-admin'
refused_upload "an upload with an API key gets a JSON 403 and its body never reaches Django" 403 \
  permission_denied -H 'X-API-Key: some-key'

live sh -c ': > /tmp/stub-django.log'
status=$(upload -H 'Authorization: Bearer superadmin' -F file=@/tmp/package-at-cap)
if [ "$status" = 201 ] && reached_django "POST /api/admin/plugins/packages/ "; then
  pass "a SuperAdmin's package of exactly PLUGINS_MAX_PACKAGE_MB reaches Django"
else
  fail "a SuperAdmin's package of exactly the cap: expected it to reach Django (201), got $status"
fi
status=$(upload -H 'Authorization: Bearer superadmin' --data-binary @/tmp/too-large)
[ "$status" = 413 ] && pass "a body more than one MiB above the cap gets 413 from nginx" \
  || fail "a body of 2.5 MiB with a 1 MiB cap: expected 413, got $status"

# 127.0.0.1 is not in this container's PLUGINS_NETWORK_SUBNET (10.235.0.0/24): a caller off the
# plugins network.
for path in /api/plugin-nodes/self/desired-state/ /api/auth/token/ / /nginx-health; do
  status=$(live curl -s -o /dev/null -w '%{http_code}' "$internal_listener$path" || true)
  [ "$status" = 403 ] && pass "the internal API listener refuses a caller outside the plugins subnet: $path" \
    || fail "the internal API listener from outside the plugins subnet: $path expected 403, got $status"
done
expect_health_server "PLUGINS_ENABLED=true"
live sh -c ': > /tmp/stub-django.log'
status=$(live curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8081/api/plugin-nodes/self/desired-state/ || true)
if [ "$status" = 404 ] && ! reached_django ""; then
  pass "on 127.0.0.1:8081 only the health server answers: an API path gets its 404 and never reaches Django"
else
  fail "an API path on 127.0.0.1:8081: expected the health server's 404, got $status"
fi
status=$(live curl -s -o /dev/null -w '%{http_code}' -H 'Host: epicstaff.test' http://127.0.0.1/ || true)
[ "$status" != 403 ] && pass "EpicStaff's server answers a caller outside the plugins subnet ($status)" \
  || fail "EpicStaff's server refused a caller outside the plugins subnet"

# A caller of EpicStaff's own server cannot send Django the internal listener's headers in any
# spelling (the stub's $http_ variables match every spelling, and would join them).
live sh -c ': > /tmp/stub-headers.log'
status=$(live curl -s -o /dev/null -w '%{http_code}' -H 'Host: epicstaff.test' \
  -H 'Authorization: PluginKey esp-check' -H "X-Plugin-Network-Secret: $gateway_secret" \
  -H 'X_Plugin_Network_Secret: forged' -H 'X-Plugin_Network-Secret: forged' \
  -H 'X-EpicStaff-On-Behalf-Of: 7' -H 'X_EpicStaff_On_Behalf_Of: 7' -H 'X-EpicStaff_On-Behalf_Of: 7' \
  -H 'X-Plugin-Development-Listener: 1' -H 'X_Plugin_Development_Listener: 1' -H 'X-Plugin_Development-Listener: 1' \
  http://127.0.0.1/api/plugin-runtime/me/ || true)
received=$(live cat /tmp/stub-headers.log)
if [ "$status" = 200 ] && [ "$received" = "secret=[-] on_behalf_of=[-] development=[-] authorization=[PluginKey esp-check] organization=[-]" ]; then
  pass "EpicStaff's own server passes Django no network secret, on-behalf-of or development listener header, in any spelling"
else
  fail "EpicStaff's own server, /api/plugin-runtime/me/: status $status, Django got other headers than expected"
fi

for path in /_epicstaff/plugin-upload-permission /api/admin/plugins/packages/upload-permission/; do
  live sh -c ': > /tmp/stub-django.log'
  status=$(live curl -s -o /dev/null -w '%{http_code}' -H 'Host: epicstaff.test' \
    -H 'Authorization: Bearer superadmin' "http://127.0.0.1$path" || true)
  if [ "$status" = 404 ] && ! reached_django "GET"; then
    pass "$path is not reachable from outside"
  else
    fail "$path from outside: expected nginx's 404, got $status"
  fi
done

# The login callback pages, asked of a plugin host: the committed files with their headers, only
# GET and HEAD, the platform's other names 404, and nothing of it reaches Django (the stub's log
# stays empty), whose gateway check would run first for anything proxied.
# plugin_host_request METHOD PATH: prints the status; headers and body go to $work_dir.
plugin_host_request() {
  live sh -c 'curl -s -X "$1" -D /tmp/headers -o /tmp/body -w "%{http_code}" \
    -H "Host: alpha.plugins.epicstaff.test" "http://127.0.0.1$2"' request "$1" "$2" || true
  live cat /tmp/headers | tr -d '\r' > "$work_dir/headers"
  live cat /tmp/body > "$work_dir/body"
}
header_values() { # $1 = header name, as nginx writes it; prints every value, sorted, |-joined
  sed -n "s/^$1: //p" "$work_dir/headers" | LC_ALL=C sort | paste -sd '|' -
}
frame_policy="frame-ancestors 'self' https://epicstaff.test"
page_policies=$(printf '%s\n' "$frame_policy" "$platform_page_policy" | LC_ALL=C sort | paste -sd '|' -)
if [ ! -d "$platform_dir" ]; then
  fail "$platform_dir is missing: the plugin hosts have no login callback pages to serve"
else
  for page in "callback.html text/html" "silent-callback.html text/html" \
    "callback.js application/javascript"; do
    read -r name content_type <<< "$page"
    expected_policies=$frame_policy
    if [ "$content_type" = text/html ]; then
      expected_policies=$page_policies
    fi
    live sh -c ': > /tmp/stub-django.log'
    status=$(plugin_host_request GET "/.well-known/epicstaff/$name")
    problems=""
    [ "$status" = 200 ] || problems="$problems status $status;"
    cmp -s "$work_dir/body" "$platform_dir/$name" || problems="$problems not the committed file;"
    [ "$(header_values Content-Type)" = "$content_type" ] \
      || problems="$problems Content-Type [$(header_values Content-Type)];"
    [ "$(header_values Content-Security-Policy)" = "$expected_policies" ] \
      || problems="$problems Content-Security-Policy [$(header_values Content-Security-Policy)];"
    [ "$(header_values Cache-Control)" = no-cache ] \
      || problems="$problems Cache-Control [$(header_values Cache-Control)];"
    [ "$(header_values X-Content-Type-Options)" = nosniff ] || problems="$problems no nosniff;"
    [ "$(header_values Origin-Agent-Cluster)" = '?1' ] || problems="$problems no Origin-Agent-Cluster;"
    # NGINX_HSTS_ENABLED=true (this script's value), over plain http: by the flag, not the scheme.
    [ "$(header_values Strict-Transport-Security)" = "max-age=31536000; includeSubDomains" ] \
      || problems="$problems Strict-Transport-Security [$(header_values Strict-Transport-Security)];"
    [ -z "$(header_values X-Frame-Options)$(header_values Set-Cookie)" ] \
      || problems="$problems X-Frame-Options or Set-Cookie sent;"
    if live grep -q . /tmp/stub-django.log; then problems="$problems reached Django;"; fi
    if [ -z "$problems" ]; then
      pass "a plugin host serves /.well-known/epicstaff/$name with its headers, without Django"
    else
      fail "/.well-known/epicstaff/$name on a plugin host:$problems"
    fi
  done
  live sh -c ': > /tmp/stub-django.log'
  status=$(plugin_host_request POST /.well-known/epicstaff/callback.html)
  if [ "$status" = 403 ] && [ "$(header_values Content-Security-Policy)" = "$page_policies" ] \
    && ! live grep -q . /tmp/stub-django.log; then
    pass "a POST to a callback page is refused (403), with the page's headers"
  else
    fail "a POST to a callback page: $status, Content-Security-Policy [$(header_values Content-Security-Policy)]"
  fi
  wrong=""
  for path in /.well-known/epicstaff/other.html /.well-known/epicstaff/callback.html/x \
    /.well-known/epicstaff/Callback.html /.well-known/epicstaff/callback.json; do
    status=$(plugin_host_request GET "$path")
    [ "$status" = 404 ] || wrong="$wrong [$path: $status]"
  done
  if [ -n "$wrong" ]; then
    fail "other names under /.well-known/epicstaff/ must stay 404:$wrong"
  elif live grep -q . /tmp/stub-django.log; then
    fail "a request for a callback page reached Django: $(live head -n 3 /tmp/stub-django.log)"
  else
    pass "every other name under /.well-known/epicstaff/ stays 404, and none reached Django"
  fi
fi

# The host proof (plugins.gateway.host_proof), live: a plugin host hands the challenge to
# Django's gateway path with the gateway secret and the identifier its name matched, and none of
# the client's headers or other parameters; only GET; EpicStaff's own server neither serves the
# location nor lets the gateway path through.
live sh -c ': > /tmp/stub-django.log; : > /tmp/stub-instance.log'
status=$(live sh -c 'curl -s -o /tmp/body -w "%{http_code}" -H "Host: alpha.plugins.epicstaff.test" \
  -H "Cookie: sessionid=s3cret" -H "Authorization: Bearer person" -H "X-Plugin-Gateway-Secret: forged" \
  -H "X-Plugin-Identifier: other" -H "X-Plugin-Host-Challenge: forged" \
  "http://127.0.0.1/.well-known/epicstaff/instance?challenge=abc_DEF-123&extra=1"' || true)
instance_log=$(live cat /tmp/stub-instance.log)
expected_instance_log="host=[localhost] gateway_secret=[$gateway_secret] identifier=[alpha] challenge=[abc_DEF-123] cookie=[-] authorization=[-] args=[-]"
if [ "$status" = 200 ] && [ "$instance_log" = "$expected_instance_log" ]; then
  pass "a plugin host hands the instance challenge to Django's gateway path with the secret and its identifier, and nothing of the client's"
else
  fail "the instance location: status $status, Django got [$instance_log], not [$expected_instance_log]"
fi
status=$(live curl -s -o /dev/null -w '%{http_code}' -X POST -H "Host: alpha.plugins.epicstaff.test" \
  "http://127.0.0.1/.well-known/epicstaff/instance?challenge=abc" || true)
[ "$status" = 403 ] && pass "the instance location takes only GET (POST: 403)" \
  || fail "a POST to the instance location answered $status, not 403"
live sh -c ': > /tmp/stub-django.log'
for path in "/.well-known/epicstaff/instance?challenge=abc" "/api/plugin-gateway/instance/"; do
  status=$(live curl -s -o /dev/null -w '%{http_code}' -H "Host: epicstaff.test" \
    -H "X-Plugin-Gateway-Secret: $gateway_secret" "http://127.0.0.1$path" || true)
  if live grep -q "plugin-gateway/instance" /tmp/stub-django.log; then
    fail "EpicStaff's own server let $path through to Django's instance proof (status $status)"
  else
    pass "EpicStaff's own server does not answer $path with the instance proof (status $status)"
  fi
done

docker rm -f "$live_container" > /dev/null
live_container=""

# The package upload route with the default PLUGINS_MAX_PACKAGE_MB=300, above the server's 50M:
# nginx compares an upload's Content-Length with the limit of every location it passes through,
# including the permission check's, which reads no body. Only the upload's headers are sent: nginx
# decides on them before it reads any of the body.
#   - an upload of 51 MiB with a made-up token gets the JSON 401 (not a 500 from the check),
#     after a 100 Continue nginx sends to read and drop the body;
#   - a SuperAdmin's gets 100 Continue and goes on to Django (the stub answers 201 without
#     waiting for the body; nginx streams uploads unbuffered);
#   - 301 MiB and one byte, more than the cap plus the framing allowance, get 413 before Django
#     is asked anything.
set_docker_arguments PLUGINS_ENABLED=true PLUGINS_MAX_PACKAGE_MB=300 DJANGO_HOST=127.0.0.1 DJANGO_PORT=$live_django_port
live_container=$(docker run -d "${docker_arguments[@]}" \
  -v "$work_dir/stub-django.conf:/etc/nginx/conf.d/zz-stub-django.conf:ro" "$image")
for _ in $(seq 50); do
  if live curl -s -o /dev/null http://127.0.0.1:8000/ 2> /dev/null; then break; fi
  sleep 0.1
done
# upload_headers AUTHORIZATION CONTENT_LENGTH: prints the status codes nginx answered, in order;
# the answer's body goes to /tmp/response in the container.
upload_headers() {
  live sh -c ': > /tmp/stub-django.log; : > /tmp/response
    curl -s -o /tmp/response -D /tmp/headers --max-time 3 -X POST -H "Host: epicstaff.test" \
      -H "Authorization: $1" -H "Content-Type: multipart/form-data; boundary=check" \
      -H "Content-Length: $2" -H "Expect: 100-continue" \
      http://127.0.0.1/api/admin/plugins/packages/ > /dev/null 2>&1
    awk "/^HTTP\\// { printf \"%s \", \$2 }" /tmp/headers' upload_headers "$@" || true
}
permission_asked() { live grep -q "^GET /api/admin/plugins/packages/upload-permission/ " /tmp/stub-django.log; }
mebibyte=1048576
statuses=$(upload_headers "Bearer made-up" $((51 * mebibyte)))
if { [ "$statuses" = "401 " ] || [ "$statuses" = "100 401 " ]; } \
  && live grep -q '"code":"not_authenticated"' /tmp/response && permission_asked; then
  pass "PLUGINS_MAX_PACKAGE_MB=300: a 51 MiB upload with a made-up token gets the JSON 401"
else
  fail "PLUGINS_MAX_PACKAGE_MB=300: a 51 MiB upload with a made-up token: statuses [$statuses], body $(live head -c 120 /tmp/response | tr '\n' ' ')"
fi
statuses=$(upload_headers "Bearer superadmin" $((51 * mebibyte)))
if [ "$statuses" = "100 201 " ] && permission_asked && reached_django "POST /api/admin/plugins/packages/ "; then
  pass "PLUGINS_MAX_PACKAGE_MB=300: a SuperAdmin's 51 MiB upload is taken and reaches Django"
else
  fail "PLUGINS_MAX_PACKAGE_MB=300: a SuperAdmin's 51 MiB upload: statuses [$statuses], expected 100 then Django's 201"
fi
statuses=$(upload_headers "Bearer superadmin" $((301 * mebibyte + 1)))
if [ "$statuses" = "413 " ] && ! permission_asked; then
  pass "PLUGINS_MAX_PACKAGE_MB=300: 301 MiB and one byte get 413 before Django is asked"
else
  fail "PLUGINS_MAX_PACKAGE_MB=300: 301 MiB and one byte: statuses [$statuses], permission asked: $(permission_asked && echo yes || echo no)"
fi
docker rm -f "$live_container" > /dev/null
live_container=""

# The same, seen from the plugins network: PLUGINS_NETWORK_SUBNET=127.0.0.0/8 makes curl inside
# the container a plugin backend. The 8081 listener reaches "Django"; EpicStaff's server and a
# plugin host refuse it before any location, so even the plugin API's own error pages (which
# would answer a refusal as 503 plugin_unavailable) never run.
set_docker_arguments PLUGINS_ENABLED=true DJANGO_HOST=127.0.0.1 DJANGO_PORT=$live_django_port \
  PLUGINS_NETWORK_SUBNET=127.0.0.0/8
live_container=$(docker run -d "${docker_arguments[@]}" \
  -v "$work_dir/stub-django.conf:/etc/nginx/conf.d/zz-stub-django.conf:ro" "$image")
for _ in $(seq 50); do
  if live curl -s -o /dev/null http://127.0.0.1:8000/ 2> /dev/null; then break; fi
  sleep 0.1
done
live sh -c ': > /tmp/stub-django.log; : > /tmp/stub-headers.log'
status=$(live curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: PluginNodeKey k' \
  -H 'X-Plugin-Network-Secret: forged' -H 'X-Plugin-Development-Listener: 1' \
  "$internal_listener/api/plugin-nodes/self/desired-state/" || true)
received=$(live cat /tmp/stub-headers.log)
if ! reached_django "GET /api/plugin-nodes/self/desired-state/"; then
  fail "the internal API listener did not pass a plugins-subnet caller on to Django ($status)"
elif [ "$received" = "secret=[$gateway_secret] on_behalf_of=[-] development=[-] authorization=[PluginNodeKey k] organization=[-]" ]; then
  pass "the internal API listener serves the node's API to the plugins subnet, with the environment's network secret and never a development listener header ($status from the stub)"
else
  # Never print the received line: on a failure it may hold the secret.
  fail "the internal API listener, node API: status $status, Django got other headers than expected"
fi
# What Django receives through the internal listener: the network secret from the environment,
# whatever the caller sends in its place (every spelling), and the caller's on-behalf-of header,
# key and organization. Without an on-behalf-of header, none reaches Django.
expected_secret="secret=[$gateway_secret]"
for case in "7|-H X-EpicStaff-On-Behalf-Of:7|$expected_secret on_behalf_of=[7]" \
  "forged|-H X-Plugin-Network-Secret:forged -H X_Plugin_Network_Secret:forged -H X-Plugin_Network-Secret:forged -H X-EpicStaff-On-Behalf-Of:7|$expected_secret on_behalf_of=[7]" \
  "none|-H X-Plugin-Network-Secret:forged|$expected_secret on_behalf_of=[-]" \
  "development|-H X-Plugin-Development-Listener:1 -H X_Plugin_Development_Listener:1 -H X-Plugin_Development-Listener:1|$expected_secret on_behalf_of=[-]"; do
  IFS='|' read -r label extra expected <<< "$case"
  live sh -c ': > /tmp/stub-headers.log'
  # shellcheck disable=SC2086  # $extra is a list of curl arguments without spaces in them.
  status=$(live curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: PluginKey esp-check' \
    -H 'X-Organization-Id: 3' $extra "$internal_listener/api/plugin-runtime/me/" || true)
  received=$(live cat /tmp/stub-headers.log)
  # The internal listener never says it is the development one, whatever the caller sends.
  if [ "$status" = 200 ] && [ "$received" = "$expected development=[-] authorization=[PluginKey esp-check] organization=[3]" ]; then
    pass "the internal API listener sends Django the environment's network secret and no development listener header ($label)"
  else
    # Never print the received line: on a failure it may hold the secret.
    fail "the internal API listener ($label): status $status, Django got other headers than expected"
  fi
done
for target in "epicstaff.test /" "epicstaff.test /api/other/" "epicstaff.test /api/admin/plugins/packages/" \
  "alpha.plugins.epicstaff.test /api/ping" "alpha.plugins.epicstaff.test /"; do
  live sh -c ': > /tmp/stub-django.log'
  status=$(live curl -s -o /dev/null -w '%{http_code}' -H "Host: ${target% *}" "http://127.0.0.1${target#* }" || true)
  if [ "$status" = 403 ] && ! reached_django ""; then
    pass "a plugins-subnet caller is refused with 403 on ${target% *}${target#* }"
  else
    fail "a plugins-subnet caller on ${target% *}${target#* }: expected 403, got $status"
  fi
done
for path in /webhooks/x /voice/x /; do
  status=$(live curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$tunnel_port$path" || true)
  if [ "$status" = 403 ]; then
    pass "a plugins-subnet caller is refused with 403 on the tunnel listener: $path"
  else
    fail "a plugins-subnet caller on the tunnel listener, $path: expected 403, got $status"
  fi
done

docker rm -f "$live_container" > /dev/null
live_container=""

# Cookies both ways, live, with plugins off and on: every upstream of EpicStaff's server is a stub
# on 127.0.0.1 that answers with its port and the Cookie header it received, tries to set a cookie
# and to clear every cookie, and sends X-Frame-Options: DENY (as Django does). A browser sends one Cookie header; a client may
# send several, and none may get through.
cat > "$work_dir/stub-upstreams.conf" << 'STUB'
server {
    listen 127.0.0.1:8000;
    listen 127.0.0.1:8001;
    listen 127.0.0.1:8009;
    listen 127.0.0.1:8010;
    listen 127.0.0.1:8050;
    listen 127.0.0.1:8200;
    default_type text/plain;
    add_header Set-Cookie "__Host-auth.refresh=planted-by-$server_port; Path=/; Secure; HttpOnly" always;
    add_header Clear-Site-Data '"cookies"' always;
    add_header X-Frame-Options DENY always;
    return 200 "$server_port cookie=[$http_cookie]";
}
STUB
for plugins_enabled in false true; do
  set_docker_arguments PLUGINS_ENABLED=$plugins_enabled CHAT_ENABLED=true \
    CHAT_UPSTREAM_URL=http://127.0.0.1:8200 DJANGO_HOST=127.0.0.1 DJANGO_PORT=$live_django_port \
    FRONTEND_HOST=127.0.0.1 FRONTEND_PORT=8001 WEBHOOK_HOST=127.0.0.1 WEBHOOK_PORT=8009 \
    AUDITOR_HOST=127.0.0.1 AUDITOR_PORT=8010 REALTIME_HOST=127.0.0.1 REALTIME_PORT=8050
  live_container=$(docker run -d "${docker_arguments[@]}" \
    -v "$work_dir/stub-upstreams.conf:/etc/nginx/conf.d/zz-stub-upstreams.conf:ro" "$image")
  for _ in $(seq 50); do
    if live curl -s -o /dev/null http://127.0.0.1:8001/ 2> /dev/null; then break; fi
    sleep 0.1
  done
  expect_health_server "PLUGINS_ENABLED=$plugins_enabled"
  wrong=""
  # "<path> <port of the upstream it must reach> <django: cookies both ways, or - for none>"
  for target in "/ 8001 -" "/plugins/weather 8001 -" "/chat 8001 -" "/chat/api/x 8200 -" \
    "/webhooks/x 8009 -" "/voice/x 8050 -" "/voice/stream 8050 -" "/realtime/x 8050 -" \
    "/auditor/api/x 8010 -" "/api/x/ 8000 django" "/admin/ 8000 django" "/rapidoc/ 8000 django" "/ws/x 8000 django" \
    "/api/storage/upload/stream 8000 django" "/api/run-session/subscribe/1/ 8000 django" \
    "/api/graphs/import-jobs/ 8000 django" "/api/source-collections/import-jobs/ 8000 django" \
    "/api/agent-definitions/import-jobs/ 8000 django" \
    "/static/x 8000 django" "/media/x 8000 django"; do
    read -r path port upstream <<< "$target"
    live sh -c 'curl -s -D /tmp/headers -o /tmp/body -H "Host: epicstaff.test" \
      -H "Cookie: __Host-auth.refresh=live-refresh" -H "Cookie: auth.refresh=live-legacy; csrftoken=x" \
      "http://127.0.0.1$1"' request "$path" || true
    answer=$(live cat /tmp/body)
    set_cookies=$(live sh -c 'grep -ci "^set-cookie:" /tmp/headers' || true)
    clear_site_data=$(live sh -c 'grep -ci "^clear-site-data:" /tmp/headers' || true)
    frame_options=$(live sh -c 'grep -i "^x-frame-options:" /tmp/headers | tr -d "\r" | paste -sd "|" -' || true)
    expected="$port cookie=[] set-cookie=0 clear-site-data=0"
    if [ "$upstream" = django ]; then
      expected="$port cookie=[__Host-auth.refresh=live-refresh; auth.refresh=live-legacy; csrftoken=x] set-cookie=1 clear-site-data=1"
    fi
    got="$answer set-cookie=$set_cookies clear-site-data=$clear_site_data"
    if [ "$got" != "$expected" ] || [ "$frame_options" != "X-Frame-Options: SAMEORIGIN" ]; then
      wrong="$wrong [$path: $got $frame_options]"
    fi
  done
  if [ -z "$wrong" ]; then
    pass "PLUGINS_ENABLED=$plugins_enabled, live: only Django's routes get cookies and may set or clear one; X-Frame-Options is nginx's alone"
  else
    fail "PLUGINS_ENABLED=$plugins_enabled, live: wrong cookies or framing rule:$wrong"
  fi
  # The tunnel listener: /webhooks/ and /voice/ reach their upstreams as on EpicStaff's server,
  # without cookies either way; every other path is nginx's 404 and reaches no upstream (each stub
  # answers 200 with its port). /webhooks and /voice get nginx's redirect to the route, relative,
  # so it keeps the tunnel's public scheme, host and port.
  # "<path> <port of the upstream it must reach, 404, or 301 and the Location>"
  wrong=""
  for target in "/webhooks/x 8009" "/voice/x 8050" "/voice/token/stream 8050" "/voice/stream 8050" \
    "/webhooks 301 /webhooks/" "/voice 301 /voice/" \
    "/ 404" "/api/x/ 404" "/admin/ 404" "/ht/ 404" "/swagger/ 404" "/rapidoc/ 404" \
    "/media/x 404" "/media/avatars/x 404" "/static/x 404" "/ws/x 404" "/realtime/x 404" \
    "/auditor/api/x 404" "/chat 404" "/chat/api/x 404" "/plugins/weather 404" \
    "/api/storage/upload/stream 404" "/api/run-session/subscribe/1/ 404" \
    "/api/graphs/import-jobs/ 404" "/api/source-collections/import-jobs/ 404" \
    "/api/agent-definitions/import-jobs/ 404"; do
    read -r path port location <<< "$target"
    status=$(live sh -c 'curl -s -D /tmp/headers -o /tmp/body -w "%{http_code}" -H "Host: epicstaff.test" \
      -H "Cookie: __Host-auth.refresh=live-refresh" "http://127.0.0.1:$2$1"' request "$path" "$tunnel_port" || true)
    answer=$(live cat /tmp/body)
    set_cookies=$(live sh -c 'grep -ci "^set-cookie:" /tmp/headers' || true)
    clear_site_data=$(live sh -c 'grep -ci "^clear-site-data:" /tmp/headers' || true)
    frame_options=$(live sh -c 'grep -i "^x-frame-options:" /tmp/headers | tr -d "\r" | paste -sd "|" -' || true)
    if [ "$port" = 404 ] || [ "$port" = 301 ]; then
      case "$answer" in
        [0-9]*" cookie=["*) got="reached the stub on ${answer%% *}" ;;
        *) got="status $status" ;;
      esac
      expected="status $port"
      if [ "$port" = 301 ]; then
        got="$got location=$(live sh -c 'sed -n "s/^[Ll]ocation: //p" /tmp/headers | tr -d "\r"' || true)"
        expected="$expected location=$location"
      fi
    else
      got="$status $answer set-cookie=$set_cookies clear-site-data=$clear_site_data"
      expected="200 $port cookie=[] set-cookie=0 clear-site-data=0"
    fi
    if [ "$got" != "$expected" ] || [ "$frame_options" != "X-Frame-Options: SAMEORIGIN" ]; then
      wrong="$wrong [$path: $got $frame_options]"
    fi
  done
  if [ -z "$wrong" ]; then
    pass "PLUGINS_ENABLED=$plugins_enabled, live: the tunnel listener on $tunnel_port serves /webhooks/ and /voice/ without cookies, and 404s EpicStaff's other routes"
  else
    fail "PLUGINS_ENABLED=$plugins_enabled, live: the tunnel listener on $tunnel_port:$wrong"
  fi
  docker rm -f "$live_container" > /dev/null
  live_container=""
done

# X-Forwarded-Proto, live, with chat and plugins on: every upstream is a stub on 127.0.0.1 that
# answers with the X-Forwarded-Proto, X-Real-IP and X-Forwarded-For it received, asked from inside
# the container, so from 127.0.0.1:
#   - NGINX_TRUSTED_PROXIES=127.0.0.0/8 with NGINX_REAL_IP_ENABLED=true, as for a load balancer in
#     front of nginx: every upstream is told the proxy's http or https, and nginx's own scheme when
#     it says nothing or anything else. The real-IP module makes $remote_addr the client's
#     (203.0.113.9, the last X-Forwarded-For entry); trust follows the connection.
#   - NGINX_TRUSTED_PROXIES=192.0.2.10, a load balancer at another address: a client that reaches
#     nginx directly is told http, whatever it claims, and keeps its own address with
#     NGINX_REAL_IP_ENABLED=true, whatever X-Forwarded-For it sends.
#   - NGINX_TRUSTED_PROXIES=none with TLS on in nginx, as on a direct install: https, whatever the
#     client claims.
cat > "$work_dir/stub-forwarded.conf" << 'STUB'
log_format stub_forwarded '$request_uri real-ip=[$http_x_real_ip]';
server {
    access_log /tmp/stub-forwarded.log stub_forwarded;
    listen 127.0.0.1:8000;
    listen 127.0.0.1:8001;
    listen 127.0.0.1:8009;
    listen 127.0.0.1:8010;
    listen 127.0.0.1:8050;
    listen 127.0.0.1:8200;
    default_type text/plain;
    return 200 "proto=[$http_x_forwarded_proto] real-ip=[$http_x_real_ip] xff=[$http_x_forwarded_for]";
}
STUB
# "<host> <path>": a location of each upstream on EpicStaff's server, and the plugin hosts' platform
# config (proxied to Django). The plugin hosts' /api/ and the internal listener are in the gateway lab.
forwarded_proto_targets=("epicstaff.test /" "epicstaff.test /chat" "epicstaff.test /chat/api/x"
  "epicstaff.test /webhooks/x" "epicstaff.test /voice/x" "epicstaff.test /voice/stream"
  "epicstaff.test /realtime/x" "epicstaff.test /auditor/api/x" "epicstaff.test /api/x/"
  "epicstaff.test /admin/" "epicstaff.test /ws/x" "epicstaff.test /api/storage/upload/stream"
  "epicstaff.test /api/graphs/import-jobs/" "epicstaff.test /api/source-collections/import-jobs/"
  "epicstaff.test /api/agent-definitions/import-jobs/"
  "epicstaff.test /api/run-session/subscribe/1/" "epicstaff.test /static/x" "epicstaff.test /media/x"
  "alpha.plugins.epicstaff.test /.well-known/epicstaff/config.json")
# $1 = description, $2 = the scheme to ask nginx in, $3 = the X-Forwarded-Proto the client sends
# (- for none; "NAME: value" sends another header instead, several are joined with |), $4 = what
# every upstream must be told. Uses the running container.
expect_forwarded_proto() {
  local target host path answer wrong="" header=() sent=()
  if [ "$3" != - ]; then
    IFS='|' read -r -a sent <<< "$3"
    for target in "${sent[@]}"; do
      case "$target" in
        *:*) header+=(-H "$target") ;;
        *) header+=(-H "X-Forwarded-Proto: $target") ;;
      esac
    done
  fi
  for target in "${forwarded_proto_targets[@]}"; do
    read -r host path <<< "$target"
    # To 127.0.0.1, with the host name as Host and, over TLS, as the server name.
    answer=$(live curl -sk --connect-to ::127.0.0.1: -H "X-Forwarded-For: 203.0.113.9" "${header[@]}" \
      "$2://$host$path" || true)
    case "$answer" in
      "proto=[$4] "*) ;;
      *) wrong="$wrong [$host$path: $answer]" ;;
    esac
  done
  if [ -z "$wrong" ]; then
    pass "$1 (${#forwarded_proto_targets[@]} locations)"
  else
    fail "$1:$wrong"
  fi
}
# The arguments = set_docker_arguments overrides, then optionally -- and extra docker run arguments.
# Starts the container as live_container and waits for its stub.
start_forwarded_proto_container() {
  local overrides=() extra=()
  while [ $# -gt 0 ] && [ "$1" != -- ]; do overrides+=("$1"); shift; done
  [ $# -gt 0 ] && shift
  extra=("$@")
  set_docker_arguments PLUGINS_ENABLED=true CHAT_ENABLED=true \
    CHAT_UPSTREAM_URL=http://127.0.0.1:8200 DJANGO_HOST=127.0.0.1 DJANGO_PORT=$live_django_port \
    FRONTEND_HOST=127.0.0.1 FRONTEND_PORT=8001 WEBHOOK_HOST=127.0.0.1 WEBHOOK_PORT=8009 \
    AUDITOR_HOST=127.0.0.1 AUDITOR_PORT=8010 REALTIME_HOST=127.0.0.1 REALTIME_PORT=8050 "${overrides[@]}"
  live_container=$(docker run -d "${docker_arguments[@]}" \
    -v "$work_dir/stub-forwarded.conf:/etc/nginx/conf.d/zz-stub-forwarded.conf:ro" "${extra[@]}" "$image")
  for _ in $(seq 50); do
    if live curl -s -o /dev/null http://127.0.0.1:8001/ 2> /dev/null; then break; fi
    sleep 0.1
  done
}
stop_forwarded_proto_container() {
  docker rm -f "$live_container" > /dev/null
  live_container=""
}

# $1 = description, $2 = the X-Forwarded-For the caller sends, $3 = the X-Real-IP and
# X-Forwarded-For Django and the chat service must be told. Uses the running container.
expect_client_address() {
  local path answer wrong=""
  for path in /api/x/ /chat/api/x; do
    answer=$(live curl -s -H "Host: epicstaff.test" -H "X-Forwarded-For: $2" "http://127.0.0.1$path" || true)
    [ "${answer#* }" = "$3" ] || wrong="$wrong [$path: $answer]"
  done
  if [ -z "$wrong" ]; then
    pass "$1"
  else
    fail "$1:$wrong"
  fi
}
# $1 = description, $2 = the X-Real-IP the plugin gateway check must be told, for a request to a
# plugin host's /api/ with X-Forwarded-For: 203.0.113.9. The check is an auth_request subrequest
# whose answer the client never sees, so the stub's log shows what it received.
expect_gateway_check_address() {
  local logged
  live sh -c ': > /tmp/stub-forwarded.log'
  live curl -s -o /dev/null -H "Host: alpha.plugins.epicstaff.test" -H "X-Forwarded-For: 203.0.113.9" \
    http://127.0.0.1/api/x || true
  logged=$(live grep -F /api/plugin-gateway/check/ /tmp/stub-forwarded.log || true)
  if [ "$logged" = "/api/plugin-gateway/check/ real-ip=[$2]" ]; then
    pass "$1"
  else
    fail "$1: the stub logged [$logged]"
  fi
}

start_forwarded_proto_container NGINX_TRUSTED_PROXIES=127.0.0.0/8 NGINX_REAL_IP_ENABLED=true
expect_client_address "live, NGINX_REAL_IP_ENABLED=true, from a trusted proxy: \$remote_addr is the client's, the last entry of X-Forwarded-For" \
  203.0.113.9 "real-ip=[203.0.113.9] xff=[203.0.113.9, 203.0.113.9]"
expect_client_address "live, NGINX_REAL_IP_ENABLED=true, from a trusted proxy that appends to a client's X-Forwarded-For: the client's own entry is ignored" \
  "198.51.100.7, 203.0.113.9" "real-ip=[203.0.113.9] xff=[198.51.100.7, 203.0.113.9, 203.0.113.9]"
expect_gateway_check_address "live, NGINX_REAL_IP_ENABLED=true, from a trusted proxy: the plugin gateway check is told the client's address" \
  203.0.113.9
# Membership of the plugins network (10.235.0.0/24 here) follows the connection, not an address in
# X-Forwarded-For: EpicStaff's server still serves the caller, and the internal API listener still
# refuses it.
main_status=$(live curl -s -o /dev/null -w '%{http_code}' -H "Host: epicstaff.test" \
  -H "X-Forwarded-For: 10.235.0.5" http://127.0.0.1/api/x/ || true)
internal_status=$(live curl -s -o /dev/null -w '%{http_code}' -H "X-Forwarded-For: 10.235.0.5" \
  http://127.0.0.2:8081/api/x/ || true)
if [ "$main_status" = 200 ] && [ "$internal_status" = 403 ]; then
  pass "live, NGINX_REAL_IP_ENABLED=true: a trusted proxy's X-Forwarded-For with a plugins-network address does not make the caller a plugin"
else
  fail "live, NGINX_REAL_IP_ENABLED=true: with a plugins-network address in X-Forwarded-For, EpicStaff's server answered $main_status (not 200) and the internal API listener $internal_status (not 403)"
fi
expect_forwarded_proto "live, from a trusted proxy that says https: every upstream is told https" http https https
expect_forwarded_proto "live, from a trusted proxy that says http: every upstream is told http" http http http
expect_forwarded_proto "live, from a trusted proxy that says nothing: every upstream is told nginx's scheme" http - http
expect_forwarded_proto "live, from a trusted proxy that says HTTPS: every upstream is told https" http HTTPS https
expect_forwarded_proto "live, from a trusted proxy that says ftp: every upstream is told nginx's scheme" http ftp http
# nginx's $http_x_forwarded_proto also matches the underscore spelling (underscores_in_headers is
# on). A proxy that sets the header on every request is safe: a client's underscore one then makes
# two values. One that only deletes the dash spelling lets a client's X_Forwarded_Proto through as
# the value. docs/setup/ssl.md requires the proxy to set it; these two pin why.
expect_forwarded_proto "live, from a trusted proxy that says https and passes on a client's X_Forwarded_Proto: http: two values, nginx's scheme" \
  http "https|X_Forwarded_Proto: http" http
expect_forwarded_proto "live, from a trusted proxy that sets nothing and passes on a client's X_Forwarded_Proto: https: the client's https, why the proxy must set the header" \
  http "X_Forwarded_Proto: https" https
expect_forwarded_proto "live, from a trusted proxy that says two values: every upstream is told nginx's scheme" \
  http "https, http" http
stop_forwarded_proto_container

start_forwarded_proto_container NGINX_TRUSTED_PROXIES=192.0.2.10 NGINX_REAL_IP_ENABLED=true
expect_forwarded_proto "live, a client that is not the trusted proxy and claims https: every upstream is told http" \
  http https http
expect_client_address "live, NGINX_REAL_IP_ENABLED=true, a client that is not the trusted proxy: its X-Forwarded-For is ignored" \
  203.0.113.9 "real-ip=[127.0.0.1] xff=[203.0.113.9, 127.0.0.1]"
expect_gateway_check_address "live, NGINX_REAL_IP_ENABLED=true, a client that is not the trusted proxy: the plugin gateway check is told its own address" \
  127.0.0.1
stop_forwarded_proto_container

start_forwarded_proto_container NGINX_TRUSTED_PROXIES=none NGINX_SSL_MODE=on
expect_forwarded_proto "live, TLS in nginx and nobody trusted, a client that claims http: every upstream is told https" \
  https http https
expect_forwarded_proto "live, TLS in nginx and nobody trusted, a client that says nothing: every upstream is told https" \
  https - https
# ngrok ends TLS at its edge and reaches the tunnel listener over http, saying https: no redirect,
# which would send the request back out through the tunnel in a loop, and the upstream is told
# nginx's own scheme (the webhook service is not a trusted proxy). EpicStaff's server, for
# contrast, redirects the same http request.
wrong=""
for path in /webhooks/x /voice/x /voice/token/stream; do
  answer=$(live curl -s -H "X-Forwarded-Proto: https" -w " status=%{http_code}" \
    "http://127.0.0.1:$tunnel_port$path" || true)
  case "$answer" in
    "proto=[http] "*" status=200") ;;
    *) wrong="$wrong [$path: $answer]" ;;
  esac
done
status=$(live curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$tunnel_port/" || true)
[ "$status" = 404 ] || wrong="$wrong [/: $status]"
main_status=$(live curl -s -o /dev/null -w '%{http_code}' -H "Host: epicstaff.test" http://127.0.0.1/webhooks/x || true)
if [ -z "$wrong" ] && [ "$main_status" = 301 ]; then
  pass "live, NGINX_SSL_MODE=on: the tunnel listener answers http without a redirect (EpicStaff's server redirects: $main_status), tells the upstream http, and 404s /"
else
  fail "live, NGINX_SSL_MODE=on: the tunnel listener:$wrong; EpicStaff's server on http answered $main_status, not 301"
fi
stop_forwarded_proto_container

# A webhook's sender, live: the X-Real-IP that /webhooks/, /voice/ and /voice/stream send their
# upstream (the stub answers with it), which the webhook service checks a trigger's allowed senders
# against. On EpicStaff's server it is the address every other route is told: the connection's,
# or, with NGINX_REAL_IP_ENABLED on and the connection from a proxy in NGINX_TRUSTED_PROXIES, the
# last address of its X-Forwarded-For. On the tunnel listener it is the rightmost X-Forwarded-For
# address outside webhook-network (the ngrok agent's, in the webhook container) when the connection
# comes from there, and the connection's otherwise, in both switch positions: never another network
# nginx is on, nor NGINX_TRUSTED_PROXIES, nor the plugins network. A caller's own X-Real-IP, in any
# spelling, never reaches the upstream.
# $1 = address, $2 = port, $3 = path, the rest = curl arguments. Prints the X-Real-IP the stub
# received, or "status <code>" when the request did not reach it (000: no connection). Asks from
# the running container, or from the container in sender_client when it is set.
sender_client=""
sender_seen() {
  local address=$1 port=$2 path=$3 answer
  shift 3
  answer=$(docker exec "${sender_client:-$live_container}" curl -s --connect-timeout 3 -m 10 \
    -w ' status=%{http_code}' -H "Host: epicstaff.test" "$@" "http://$address:$port$path" || true)
  case "$answer" in
    *"real-ip=["*"] status=200")
      answer=${answer#*real-ip=[}
      echo "${answer%%]*}"
      ;;
    *) echo "status ${answer##*status=}" ;;
  esac
}
# $1 = description; the rest = "<address>|<port>|<expected sender>|<X-Forwarded-For, or ->|<another
# header, or nothing>" entries, each asked of the three routes. Uses the running container.
expect_senders() {
  local description=$1 entry address port expected forwarded_for extra path seen wrong="" header
  shift
  for entry in "$@"; do
    IFS='|' read -r address port expected forwarded_for extra <<< "$entry"
    header=()
    if [ "$forwarded_for" != - ]; then header+=(-H "X-Forwarded-For: $forwarded_for"); fi
    if [ -n "$extra" ]; then header+=(-H "$extra"); fi
    for path in /webhooks/x /voice/x /voice/stream; do
      seen=$(sender_seen "$address" "$port" "$path" "${header[@]}")
      if [ "$seen" != "$expected" ]; then
        wrong="$wrong [$address:$port$path, X-Forwarded-For $forwarded_for${extra:+, $extra}: $seen, not $expected]"
      fi
    done
  done
  if [ -z "$wrong" ]; then
    pass "$description"
  else
    fail "$description:$wrong"
  fi
}

start_forwarded_proto_container NGINX_TRUSTED_PROXIES=none
expect_senders "live, NGINX_TRUSTED_PROXIES=none: EpicStaff's server names the connection as a webhook's sender, whatever X-Forwarded-For or X-Real-IP the caller sends" \
  "127.0.0.1|80|127.0.0.1|1.2.3.4|" "127.0.0.1|80|127.0.0.1|-|" \
  "127.0.0.1|80|127.0.0.1|1.2.3.4|X-Real-IP: 203.0.113.66" "127.0.0.1|80|127.0.0.1|-|X_Real_IP: 203.0.113.66" \
  "127.0.0.1|$tunnel_port|127.0.0.1|1.2.3.4|X-Real-IP: 203.0.113.66"
stop_forwarded_proto_container

# $1 = description, $2 = the X-Real-IP Django must be told for a request with X-Forwarded-For:
# 203.0.113.7: the webhook routes' sender must follow the same rule. Uses the running container.
expect_django_address() {
  local answer
  answer=$(live curl -s -H "Host: epicstaff.test" -H "X-Forwarded-For: 203.0.113.7" http://127.0.0.1/api/x/ || true)
  answer=${answer#*real-ip=[}
  answer=${answer%%]*}
  if [ "$answer" = "$2" ]; then
    pass "$1"
  else
    fail "$1: /api/x/ was told [$answer], not [$2]"
  fi
}

# A proxy in NGINX_TRUSTED_PROXIES (127.0.0.0/8: the caller here), with the switch off: its
# X-Forwarded-For is believed nowhere, so the sender is the proxy's own address. The tunnel
# listener (on every address here: the container has no webhook-network) ignores it too.
start_forwarded_proto_container "NGINX_TRUSTED_PROXIES=127.0.0.0/8, 192.0.2.10" NGINX_REAL_IP_ENABLED=false
expect_senders "live, NGINX_REAL_IP_ENABLED=false, from a proxy in NGINX_TRUSTED_PROXIES: EpicStaff's server names the proxy as a webhook's sender, whatever X-Forwarded-For or X-Real-IP it sends" \
  "127.0.0.1|80|127.0.0.1|203.0.113.7|" "127.0.0.1|80|127.0.0.1|198.51.100.1, 203.0.113.7|" \
  "127.0.0.1|80|127.0.0.1|-|" "127.0.0.1|80|127.0.0.1|203.0.113.7|X-Real-IP: 203.0.113.66" \
  "127.0.0.1|80|127.0.0.1|203.0.113.7|X_Real_IP: 203.0.113.66"
expect_django_address "live, NGINX_REAL_IP_ENABLED=false, from a proxy in NGINX_TRUSTED_PROXIES: Django's routes are told the proxy's address, as the webhook routes are" \
  127.0.0.1
expect_senders "live, NGINX_REAL_IP_ENABLED=false: the tunnel listener does not believe NGINX_TRUSTED_PROXIES either" \
  "127.0.0.1|$tunnel_port|127.0.0.1|203.0.113.7|X-Real-IP: 203.0.113.66"
stop_forwarded_proto_container

# The same proxy with the switch on: the sender is the last address of its X-Forwarded-For (not
# recursive, so a listed address there is taken as it is), never the caller's X-Real-IP. The tunnel
# listener still does not believe NGINX_TRUSTED_PROXIES: its own real-IP lines replace the http
# level's.
start_forwarded_proto_container "NGINX_TRUSTED_PROXIES=127.0.0.0/8, 192.0.2.10" NGINX_REAL_IP_ENABLED=true
expect_senders "live, NGINX_REAL_IP_ENABLED=true, from a proxy in NGINX_TRUSTED_PROXIES: EpicStaff's server names the last X-Forwarded-For address as a webhook's sender, never the caller's X-Real-IP" \
  "127.0.0.1|80|203.0.113.7|203.0.113.7|" "127.0.0.1|80|203.0.113.7|198.51.100.1, 203.0.113.7|" \
  "127.0.0.1|80|192.0.2.10|203.0.113.7, 192.0.2.10|" "127.0.0.1|80|127.0.0.1|-|" \
  "127.0.0.1|80|203.0.113.7|203.0.113.7|X-Real-IP: 203.0.113.66" \
  "127.0.0.1|80|203.0.113.7|203.0.113.7|X_Real_IP: 203.0.113.66"
expect_django_address "live, NGINX_REAL_IP_ENABLED=true, from a proxy in NGINX_TRUSTED_PROXIES: Django's routes are told the client's address, as the webhook routes are" \
  203.0.113.7
expect_senders "live, NGINX_REAL_IP_ENABLED=true: the tunnel listener does not inherit NGINX_TRUSTED_PROXIES, so the proxy is its own sender there" \
  "127.0.0.1|$tunnel_port|127.0.0.1|203.0.113.7|X-Real-IP: 203.0.113.66"
stop_forwarded_proto_container

# A caller that is not in NGINX_TRUSTED_PROXIES is its own sender in both switch positions,
# whatever X-Forwarded-For or X-Real-IP it sends.
for real_ip_enabled in false true; do
  start_forwarded_proto_container NGINX_TRUSTED_PROXIES=192.0.2.10 NGINX_REAL_IP_ENABLED=$real_ip_enabled
  expect_senders "live, NGINX_REAL_IP_ENABLED=$real_ip_enabled, a caller that is not in NGINX_TRUSTED_PROXIES: its X-Forwarded-For is ignored, it is its own sender" \
    "127.0.0.1|80|127.0.0.1|203.0.113.7|" "127.0.0.1|80|127.0.0.1|203.0.113.7|X-Real-IP: 203.0.113.66" \
    "127.0.0.1|$tunnel_port|127.0.0.1|203.0.113.7|"
  stop_forwarded_proto_container
done

# The tunnel listener's trust needs networks: nginx joins two internal ones of its own (no way out),
# one standing in for webhook-network, where it is named $tunnel_alias as in the stack, and one for
# every other network nginx is on (backend-network, where about every service is). A client
# container on each asks it, as the ngrok agent (in the webhook container) and any other service
# would.
tunnel_network=epicstaff-nginx-check-$$-$RANDOM
other_network=$tunnel_network-other
docker network create --internal "$tunnel_network" > /dev/null
docker network create --internal "$other_network" > /dev/null
tunnel_network_subnet=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' "$tunnel_network")
# $1 = the client's network; prints the name of a client container started on it, which curl runs
# in (the nginx image has it).
start_client_container() {
  docker run -d --name "epicstaff-nginx-check-client-$$-$RANDOM" --network "$1" --entrypoint sleep "$image" 600
}
tunnel_client=$(start_client_container "$tunnel_network")
client_containers+=("$tunnel_client")
other_client=$(start_client_container "$other_network")
client_containers+=("$other_client")
tunnel_client_address=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$tunnel_network\").IPAddress}}" "$tunnel_client")
other_client_address=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$other_network\").IPAddress}}" "$other_client")
# $1 = named (nginx is $tunnel_alias on the tunnel network) or unnamed; the rest =
# set_docker_arguments overrides. Starts nginx on both networks and writes its address on the
# tunnel network to $work_dir/tunnel-address, on the other one to $work_dir/other-address.
start_tunnel_network_container() {
  local network="name=$tunnel_network"
  [ "$1" = named ] && network="$network,alias=$tunnel_alias"
  shift
  start_forwarded_proto_container "network:$network" "$@" -- --network "$other_network"
  docker inspect -f "{{(index .NetworkSettings.Networks \"$tunnel_network\").IPAddress}}" "$live_container" \
    > "$work_dir/tunnel-address"
  docker inspect -f "{{(index .NetworkSettings.Networks \"$other_network\").IPAddress}}" "$live_container" \
    > "$work_dir/other-address"
}
# $1 = description, $2 = text nginx's start-up log must hold, or - for no tunnel listener warning.
expect_tunnel_start_up() {
  docker logs "$live_container" > "$work_dir/start-up-log" 2>&1
  if [ "$2" = - ]; then
    if grep -qF "WARNING: the webhook tunnel listener" "$work_dir/start-up-log"; then
      fail "$1: $(grep -F "WARNING: the webhook tunnel listener" "$work_dir/start-up-log")"
    else
      pass "$1"
    fi
  elif grep -qF -- "$2" "$work_dir/start-up-log"; then
    pass "$1"
  else
    fail "$1: no [$2] in the start-up log: $(tail -n 3 "$work_dir/start-up-log" | tr '\n' ' ')"
  fi
}

start_tunnel_network_container named NGINX_TRUSTED_PROXIES=none
tunnel_address=$(cat "$work_dir/tunnel-address")
other_address=$(cat "$work_dir/other-address")
expect_tunnel_start_up "live, nginx named $tunnel_alias on the tunnel network starts without a tunnel listener warning" -
live nginx -T > "$work_dir/out" 2> /dev/null || true
if has_directive "listen $tunnel_address:$tunnel_port;" && has_directive "set_real_ip_from $tunnel_network_subnet;" \
  && [ "$(directives | grep -c 'set_real_ip_from')" -eq 2 ] && has_directive "set_real_ip_from unix:;" \
  && ! has_directive "listen $tunnel_port;"; then
  pass "live, the tunnel listener listens on nginx's address on the tunnel network alone ($tunnel_address) and trusts that network alone ($tunnel_network_subnet, and unix:, which no TCP connection matches)"
else
  fail "live, the tunnel listener's listen and set_real_ip_from lines: [$(directives | grep -E "listen [0-9.:]*$tunnel_port;|set_real_ip_from" | paste -sd ';' -)], not listen $tunnel_address:$tunnel_port and set_real_ip_from $tunnel_network_subnet and unix: alone"
fi
sender_client=$tunnel_client
expect_senders "live, from the tunnel network (the ngrok agent's): the tunnel listener names the rightmost X-Forwarded-For address outside it as a webhook's sender, and the connection's own without one" \
  "$tunnel_address|$tunnel_port|203.0.113.7|203.0.113.7|" \
  "$tunnel_address|$tunnel_port|203.0.113.7|198.51.100.1, 203.0.113.7|" \
  "$tunnel_address|$tunnel_port|$tunnel_client_address|-|" \
  "$tunnel_address|$tunnel_port|203.0.113.7|203.0.113.7|X-Real-IP: 203.0.113.66" \
  "$tunnel_address|$tunnel_port|$tunnel_client_address|-|X_Real_IP: 203.0.113.66"
expect_senders "live, EpicStaff's server never trusts the tunnel network: a port Docker publishes reaches nginx from a gateway in a Docker network" \
  "$tunnel_address|80|$tunnel_client_address|203.0.113.7|"
sender_client=$other_client
expect_senders "live, from another network nginx is on: the tunnel listener is out of reach, at nginx's address there and on the tunnel network, so no X-Forwarded-For names a sender" \
  "$other_address|$tunnel_port|status 000|203.0.113.7|" \
  "$tunnel_address|$tunnel_port|status 000|203.0.113.7|"
expect_senders "live, from another network nginx is on: EpicStaff's server names the caller itself, whatever its X-Forwarded-For" \
  "$other_address|80|$other_client_address|203.0.113.7|"
sender_client=""
expect_senders "live, the tunnel listener is out of reach on loopback too" \
  "127.0.0.1|$tunnel_port|status 000|203.0.113.7|"
stop_forwarded_proto_container

# NGINX_REAL_IP_ENABLED=true with the other network listed as the load balancer: EpicStaff's server
# believes that network's X-Forwarded-For, the tunnel listener still the tunnel network's alone.
other_network_subnet=$(docker network inspect -f '{{(index .IPAM.Config 0).Subnet}}' "$other_network")
start_tunnel_network_container named "NGINX_TRUSTED_PROXIES=$other_network_subnet" NGINX_REAL_IP_ENABLED=true
tunnel_address=$(cat "$work_dir/tunnel-address")
other_address=$(cat "$work_dir/other-address")
sender_client=$tunnel_client
expect_senders "live, NGINX_REAL_IP_ENABLED=true: the tunnel listener still names the rightmost X-Forwarded-For address outside the tunnel network as a webhook's sender" \
  "$tunnel_address|$tunnel_port|203.0.113.7|198.51.100.1, 203.0.113.7|" \
  "$tunnel_address|$tunnel_port|$tunnel_client_address|-|X-Real-IP: 203.0.113.66"
expect_senders "live, NGINX_REAL_IP_ENABLED=true: EpicStaff's server does not believe the tunnel network, which is not listed" \
  "$tunnel_address|80|$tunnel_client_address|203.0.113.7|"
sender_client=$other_client
expect_senders "live, NGINX_REAL_IP_ENABLED=true, from the listed network: EpicStaff's server names the last X-Forwarded-For address, the tunnel listener stays out of reach" \
  "$other_address|80|203.0.113.7|198.51.100.1, 203.0.113.7|" \
  "$other_address|$tunnel_port|status 000|203.0.113.7|"
sender_client=""
stop_forwarded_proto_container

# Without the name the listener listens on every address, the listed network's too: it must still
# trust nobody there, not inherit NGINX_TRUSTED_PROXIES.
start_tunnel_network_container unnamed "NGINX_TRUSTED_PROXIES=$other_network_subnet" NGINX_REAL_IP_ENABLED=true
other_address=$(cat "$work_dir/other-address")
sender_client=$other_client
expect_senders "live, NGINX_REAL_IP_ENABLED=true, nginx not named $tunnel_alias: the tunnel listener does not inherit NGINX_TRUSTED_PROXIES, its caller from the listed network is its own sender" \
  "$other_address|$tunnel_port|$other_client_address|203.0.113.7|"
expect_senders "live, NGINX_REAL_IP_ENABLED=true, nginx not named $tunnel_alias: EpicStaff's server believes the listed network" \
  "$other_address|80|203.0.113.7|203.0.113.7|"
sender_client=""
stop_forwarded_proto_container

# Without the name, nothing tells nginx which network is the ngrok agent's: it fails closed.
start_tunnel_network_container unnamed NGINX_TRUSTED_PROXIES=none
tunnel_address=$(cat "$work_dir/tunnel-address")
other_address=$(cat "$work_dir/other-address")
expect_tunnel_start_up "live, nginx not named $tunnel_alias on any network warns at start-up" \
  "WARNING: the webhook tunnel listener (8083) trusts no X-Forwarded-For: the name $tunnel_alias does not resolve."
sender_client=$tunnel_client
expect_senders "live, nginx not named $tunnel_alias: the tunnel listener trusts no network, so every caller is its own sender" \
  "$tunnel_address|$tunnel_port|$tunnel_client_address|203.0.113.7|"
sender_client=$other_client
expect_senders "live, nginx not named $tunnel_alias: the tunnel listener listens on every address, and trusts no caller there either" \
  "$other_address|$tunnel_port|$other_client_address|203.0.113.7|"
sender_client=""
stop_forwarded_proto_container

start_tunnel_network_container named NGINX_TRUSTED_PROXIES=none PLUGINS_ENABLED=false \
  "PLUGINS_NETWORK_SUBNET=$tunnel_network_subnet"
tunnel_address=$(cat "$work_dir/tunnel-address")
expect_tunnel_start_up "live, a tunnel network inside PLUGINS_NETWORK_SUBNET warns at start-up" \
  "overlaps the plugins network ($tunnel_network_subnet), which is never trusted."
sender_client=$tunnel_client
expect_senders "live, the tunnel listener never trusts the plugins network ($tunnel_network_subnet here): its caller is its own sender" \
  "$tunnel_address|$tunnel_port|$tunnel_client_address|203.0.113.7|"
sender_client=""
stop_forwarded_proto_container

start_tunnel_network_container named NGINX_TRUSTED_PROXIES=none "PLUGINS_NETWORK_SUBNET=$tunnel_network_subnet"
tunnel_address=$(cat "$work_dir/tunnel-address")
sender_client=$tunnel_client
expect_senders "live, PLUGINS_ENABLED=true: the tunnel listener still refuses the plugins network when its caller names another sender" \
  "$tunnel_address|$tunnel_port|status 403|203.0.113.7|"
sender_client=""
stop_forwarded_proto_container

# The webhook service believes X-Real-IP only from the addresses $tunnel_alias resolves to in its
# own container (WEBHOOK_TRUSTED_PROXY_HOST), so nginx's requests to it must come from that one
# address, on both of nginx's servers. A stand-in for the webhook service, on both networks as in
# the stack and named $webhook_upstream_alias on the tunnel network alone, answers with the address
# each request came from; nginx proxies to it by that name, as src/docker-compose.yaml has it do.
cat > "$work_dir/stub-webhook-upstream.conf" << 'STUB'
server {
    listen 8009;
    location / {
        default_type text/plain;
        return 200 'peer=[$remote_addr]';
    }
}
STUB
if [ -z "$webhook_upstream_alias" ]; then
  fail "live, nginx's requests to the webhook service: src/docker-compose.yaml names no webhook service on webhook-network to proxy to"
else
  webhook_upstream=$(docker run -d --name "epicstaff-nginx-check-upstream-$$-$RANDOM" \
    --network "name=$tunnel_network,alias=$webhook_upstream_alias" --network "$other_network" \
    -v "$work_dir/stub-webhook-upstream.conf:/etc/nginx/conf.d/default.conf:ro" "$image")
  client_containers+=("$webhook_upstream")
  start_tunnel_network_container named NGINX_TRUSTED_PROXIES=none "WEBHOOK_HOST=$webhook_upstream_alias"
  tunnel_address=$(cat "$work_dir/tunnel-address")
  other_address=$(cat "$work_dir/other-address")
  trusted_proxy_addresses=$(docker exec "$webhook_upstream" getent ahostsv4 "$tunnel_alias" | awk '{ print $1 }' \
    | LC_ALL=C sort -u | paste -sd ' ' -)
  # $1 = the client container, $2 = address, $3 = port. Prints the stand-in's answer, or the status.
  webhook_upstream_peer() {
    local answer
    answer=$(docker exec "$1" curl -s --connect-timeout 3 -m 10 -w ' status=%{http_code}' \
      -H "Host: epicstaff.test" "http://$2:$3/webhooks/x" || true)
    case "$answer" in
      "peer=["*"] status=200") answer=${answer#peer=[}; echo "${answer%%]*}" ;;
      *) echo "status ${answer##*status=}" ;;
    esac
  }
  tunnel_listener_peer=$(webhook_upstream_peer "$tunnel_client" "$tunnel_address" "$tunnel_port")
  main_server_peer=$(webhook_upstream_peer "$other_client" "$other_address" 80)
  if [ "$trusted_proxy_addresses" = "$tunnel_address" ] && [ "$tunnel_listener_peer" = "$tunnel_address" ] \
    && [ "$main_server_peer" = "$tunnel_address" ]; then
    pass "live, nginx's requests to the webhook service ($webhook_upstream_alias) come from its address on the tunnel network ($tunnel_address), the one $tunnel_alias resolves to there, from the tunnel listener and EpicStaff's server alike"
  else
    fail "live, nginx's requests to the webhook service must come from the address $tunnel_alias resolves to in it [$trusted_proxy_addresses], nginx's on the tunnel network [$tunnel_address]: from the tunnel listener [$tunnel_listener_peer], from EpicStaff's server [$main_server_peer]"
  fi
  stop_forwarded_proto_container
fi
docker rm -f "${client_containers[@]}" > /dev/null
client_containers=()
docker network rm "$other_network" > /dev/null
other_network=""
docker network rm "$tunnel_network" > /dev/null
tunnel_network=""

# Which server answers a host name, live: EpicStaff's (the frontend stub's "proto=" answer), the
# plugin hosts' (the static login callback page), or the one that closes every other name under
# the template's parent without an answer (curl gets no status). $1 = scheme, $2 = host name.
served_by() {
  local scheme=$1 host=$2 port=80 answer
  [ "$scheme" = https ] && port=443
  answer=$(live curl -sk --resolve "$host:$port:127.0.0.1" -w ' status=%{http_code}' \
    "$scheme://$host/.well-known/epicstaff/callback.html" 2> /dev/null || true)
  case "$answer" in
    proto=*" status=200") echo epicstaff ;;
    *" status=200") echo plugin ;;
    *"status=000") echo closed ;;
    *) echo "other(${answer##* })" ;;
  esac
}
# $1 = description; the rest = "<scheme> <host> <expected server>" entries.
expect_served_by() {
  local description=$1 entry scheme host expected actual wrong=""
  shift
  for entry in "$@"; do
    read -r scheme host expected <<< "$entry"
    actual=$(served_by "$scheme" "$host")
    [ "$actual" = "$expected" ] || wrong="$wrong [$scheme://$host: $actual, not $expected]"
  done
  if [ -z "$wrong" ]; then
    pass "$description"
  else
    fail "$description:$wrong"
  fi
}

# Unknown names under the parent, live, with a nested, a flat and a prefixed template: a plugin
# host reaches the plugin hosts' server, every other name under the parent is closed (a wildcard
# DNS record sends any made-up name here), and EpicStaff's own host, the parent itself, an IP
# address and every name outside the parent still reach EpicStaff's server.
start_forwarded_proto_container NGINX_TRUSTED_PROXIES=none "PLUGINS_HOST_TEMPLATE={id}.plugins.epicstaff.test"
expect_served_by "live, a nested template: plugin hosts, unknown names under the parent and everything else reach the right server" \
  "http alpha.plugins.epicstaff.test plugin" "http a.alpha.plugins.epicstaff.test closed" \
  "http $(printf 'a%.0s' $(seq 33)).plugins.epicstaff.test closed" "http x_y.plugins.epicstaff.test closed" \
  "http epicstaff.test epicstaff" "http plugins.epicstaff.test epicstaff" "http 127.0.0.1 epicstaff" \
  "http other.test epicstaff"
stop_forwarded_proto_container

for ssl_mode in off on; do
  scheme=http
  [ "$ssl_mode" = on ] && scheme=https
  start_forwarded_proto_container NGINX_TRUSTED_PROXIES=none NGINX_SSL_MODE=$ssl_mode \
    "NGINX_SERVER_NAME=staff.epicstaff.test alias.epicstaff.test" "PLUGINS_HOST_TEMPLATE={id}-app.epicstaff.test" \
    DJANGO_FRONTEND_BASE_URL=$scheme://staff.epicstaff.test
  expect_served_by "live, NGINX_SSL_MODE=$ssl_mode, a flat template beside EpicStaff: plugin hosts, unknown names under the parent, EpicStaff's own host and its NGINX_SERVER_NAME alias reach the right server" \
    "$scheme alpha-app.epicstaff.test plugin" "$scheme alpha.epicstaff.test closed" \
    "$scheme a.alpha-app.epicstaff.test closed" "$scheme -app.epicstaff.test closed" \
    "http alpha.epicstaff.test closed" "$scheme staff.epicstaff.test epicstaff" \
    "$scheme STAFF.EpicStaff.test epicstaff" "$scheme alias.epicstaff.test epicstaff" \
    "$scheme epicstaff.test epicstaff" "$scheme 127.0.0.1 epicstaff"
  stop_forwarded_proto_container
done

start_forwarded_proto_container NGINX_TRUSTED_PROXIES=none "PLUGINS_HOST_TEMPLATE=app-{id}.epicstaff.test"
expect_served_by "live, a prefixed template: the prefix decides the plugin hosts, and EpicStaff's own host is kept" \
  "http app-alpha.epicstaff.test plugin" "http alpha-app.epicstaff.test closed" \
  "http app-.epicstaff.test closed" "http epicstaff.test epicstaff"
stop_forwarded_proto_container

if [ "$failures" -ne 0 ]; then
  echo "FAILED: $failures check(s)"
  exit 1
fi
echo "All template checks passed."
