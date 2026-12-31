# EpicStaff on Podman

This guide runs the same `src/docker-compose.yaml` that Docker runs. `podman compose` hands the file
to Docker Compose v2, which talks to Podman through Podman's Docker-compatible API socket. The compose
file defines every service, volume, network, limit and hardening setting, so this guide lists no
services: whatever the compose file starts under Docker, it starts here.

The steps mirror the README's [Quick Setup](README.md#-quick-setup) and
[`scripts/install.sh`](scripts/install.sh), with Podman in place of Docker. They give a development
install for your own machine. For a server, use the production steps in the
[wiki](https://github.com/EpicStaff/EpicStaff/wiki/How-to-Install-EpicStaff).

## 1. Prerequisites

- A Linux host with cgroup v2 (`stat -fc %T /sys/fs/cgroup` prints `cgroup2fs`).
- Podman 5.x, with `/etc/subuid` and `/etc/subgid` entries for your user (rootless Podman needs them).
- Docker Compose v2, 2.24.4 or later, as the `docker-compose` binary. You do not need the Docker
  engine. Use the binary from your distribution or from the
  [Compose releases page](https://github.com/docker/compose/releases).
- Git, and Python 3.12 or 3.13 for the setup tool.

Do not use `podman-compose` (the Python tool) as the provider: the compose file depends on
`depends_on` conditions (`service_healthy`, `service_completed_successfully`), profiles and
long-syntax volumes, which Docker Compose v2 handles.

## 2. Connect Docker Compose to Podman

Start Podman's API socket and point Compose at it:

```bash
systemctl --user enable --now podman.socket
export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/podman/podman.sock"
export PODMAN_COMPOSE_PROVIDER="$(command -v docker-compose)"
podman compose version   # must print "Docker Compose version v2..."
```

Put the two `export` lines in your shell profile, so every later `podman compose` uses them.

No service in the compose file mounts a container socket. Never add the Podman socket to a service:
anything running in that container would control every container of your user.

## 3. Prepare the host (rootless Podman)

Rootless Podman has limits that Docker does not. Check each before the first start:

- **Ports below 1024.** nginx publishes `NGINX_HTTP_PORT` (80) and `NGINX_HTTPS_PORT` (443). A
  rootless user cannot bind them unless you lower the limit on the host:

  ```bash
  echo 'net.ipv4.ip_unprivileged_port_start=80' | sudo tee /etc/sysctl.d/99-epicstaff-podman.conf
  sudo sysctl --system
  ```

  Or set both ports to 1024 or higher in `src/.env` (step 4) and include the port in the public
  URLs.
- **Resource limits.** Every service sets `mem_limit` and `pids_limit`, and about half set `cpus`.
  Rootless Podman can apply them only when systemd delegates the `cpu`, `memory` and `pids`
  controllers to your user. If
  `cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/cgroup.controllers` does not list all three:

  ```bash
  sudo mkdir -p /etc/systemd/system/user@.service.d
  printf '[Service]\nDelegate=cpu cpuset io memory pids\n' | \
      sudo tee /etc/systemd/system/user@.service.d/delegate.conf
  sudo systemctl daemon-reload
  ```

  Then log out and in again.
- **Healthchecks.** Podman runs healthchecks with systemd timers. Most services wait for another
  service to be healthy, so on a host without a systemd user session (for example WSL without
  systemd) `up` waits until it times out.
- **Keep the stack running.** Rootless containers stop when you log out and do not come back after
  a reboot unless you allow it:

  ```bash
  loginctl enable-linger "$USER"
  systemctl --user enable podman-restart.service
  ```

- **SELinux** (Fedora, RHEL and similar). The compose file bind-mounts files from `src/` (nginx
  templates, `redis.conf`, entrypoint scripts) without an SELinux label option. After cloning
  (step 4), give them a label containers may read:

  ```bash
  chcon -R -t container_file_t EpicStaff/src
  ```

## 4. Get the code and write `src/.env`

```bash
git clone -b main https://github.com/EpicStaff/EpicStaff.git
cd EpicStaff
python3 -m pip install --user pyyaml==6.0.3
python3 scripts/envtool.py --setup --dev
```

On distributions that mark the system Python as externally managed (Debian 12+, Ubuntu 23.04+),
`pip install --user` is refused. Install PyYAML in a virtual environment instead, without
`--user`, and run `envtool.py` with that environment active:
`python3 -m venv .venv && . .venv/bin/activate && pip install pyyaml==6.0.3`.

`envtool.py --setup --dev` asks which optional features to turn on and writes `src/.env` with
development defaults, as the README's install does. `COMPOSE_PROFILES` in that file decides which
optional services start.

**The development defaults are for trying EpicStaff on your own machine only.**

## 5. Create the external volumes and network

The compose file marks a few volumes and one network as `external`, so `podman compose down -v`
never deletes them. Create them once, with the same names [`scripts/install.sh`](scripts/install.sh)
uses (put your `INSTANCE_PREFIX` in front of each volume name if you set one).

**If the `crew_pgdata` volume already exists, EpicStaff was installed on this computer before.**
That database keeps its old passwords and does not accept the new ones in your new `src/.env`.
To keep the data, start the earlier install with its own `src/.env`. To start from zero, delete
the old volumes (`sandbox_venvs`, `crew_pgdata`, `media_data`, `opensearch_data`, `storage_data`)
first. This cannot be undone.

```bash
for volume in sandbox_venvs crew_pgdata media_data opensearch_data storage_data; do
    podman volume create "$volume"
done
podman network inspect mcp-network >/dev/null 2>&1 || podman network create mcp-network
```

If `up` stops because an external volume or network does not exist, the compose file has gained
one: create it the same way. The exception is `storage_data` when
`podman volume ls` lists `src_rustfs_data` but no `storage_data`
(releases up to v1.7.x): the stored files are still in that project volume, so follow
step 5 of [Upgrading to a newer release](.github/release-bundle/INSTALL.md#upgrading-to-a-newer-release)
(with `podman` in place of `docker`), or the new volume starts empty.

## 6. Build and start

```bash
cd src
podman compose up --build -d
podman compose ps
```

The first start builds every image and can take a long time. Then open http://localhost (add the
port if you changed `NGINX_HTTP_PORT`).

If the build stops because Compose wants `buildx` or Bake, build with Podman's own builder:

```bash
DOCKER_BUILDKIT=0 COMPOSE_BAKE=false podman compose up --build -d
```

To stop: `podman compose down`. To read a service's log: `podman compose logs <service>`.

## 7. What may break under Podman

These compose features behave differently under Podman, mostly when it runs rootless. None of them
has been tried. If a service fails, fix the host; do not remove `cap_drop`, `no-new-privileges`,
`read_only` or a limit from the compose file to make it start, because they keep user code and
plugins contained.

| Compose feature | Where | Risk |
|---|---|---|
| `cap_add: BPF`, `NET_ADMIN` | `es_plugins` (`plugins` profile) | The plugin node loads a cgroup BPF program that stops plugins from binding ports, and does not start without it. Rootless Podman most likely cannot load it. |
| `cap_add: NET_ADMIN` and an iptables firewall at startup | `sandbox_worker`; `plugins_egress` (`plugins` profile) | Both stop when they cannot install the firewall. Rootless Podman cannot load kernel modules, so the host must already have the netfilter modules the firewall uses. |
| `cap_add: NET_ADMIN` and an iptables firewall for library builds | `sandbox_new` | Without the firewall it still starts, but refuses to build custom libraries from source archives. |
| Landlock | `sandbox_worker` | The worker refuses to run code without Landlock (`SANDBOX_REQUIRE_ISOLATION`). Podman's seccomp profile must allow the Landlock system calls. |
| `ulimits: memlock: -1` | `opensearch` (`auditor` profile) | A rootless container cannot raise a limit above your user's own hard limit. Raise `memlock` for your user in `/etc/security/limits.d/`, or leave `auditor` out of `COMPOSE_PROFILES`. |
| `logging: driver: json-file` with `max-size` / `max-file` | every service | Podman maps `json-file` to its own log format. If it ignores the rotation options, logs grow without bound. |
| `extra_hosts: host.docker.internal:host-gateway` | `crew` | Needs a Podman version that resolves `host-gateway`. |
| `internal: true` networks, a fixed subnet, network aliases | `plugins-network`, `webhook-network`, `plugins-db-network`, `sandbox-worker-network` (with `SANDBOX_BLOCK_NETWORK=true`), `monitoring-network`, `sandbox-monitoring-network` | Supported by Podman's netavark network stack, not by the older CNI stack. |
| Published ports, client addresses | `epicstaff-nginx` | Rootless port forwarding can hide the client's address. Webhook triggers that limit their senders then see one address for every sender (see "Allowed Senders" in the [Webhook User Guide](docs/webhook/Webhook_User_Guide.md)). |
