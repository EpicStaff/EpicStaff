# Installing EpicStaff from a release bundle

This folder is everything a release needs to run: the compose file with every EpicStaff image
pinned by digest, the configuration it mounts (nginx, redis and the optional profiles), and the
tool that writes `src/.env`. No clone of the source is needed.

Run every command below from this folder (`epicstaff-<tag>/`) unless it says otherwise.

**The host has no internet access** (it cannot reach `ghcr.io` or Docker Hub)? Follow
[INSTALL-NO-INTERNET.md](INSTALL-NO-INTERNET.md) alongside this page: it copies every image to a
registry of your own first.

## Requirements

- Docker with the Compose plugin.
- Python 3.12 with `pyyaml==6.0.3` to run the setup tool, or none at all if you run it in the
  `python` container shown below.

## Install

### 1. Write `src/.env`

The setup tool asks for the public URL, how HTTPS is handled, which features to turn on and how
long to keep data, and generates every password and key. Keep `src/.env` private and back it up:
the databases are created with the credentials in it.

```bash
# With Python on the host
python scripts/envtool.py --setup

# Only Docker: macOS / Linux
docker run --rm -it --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/repo" -w /repo python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db sh -c "pip install -q --user --disable-pip-version-check pyyaml==6.0.3 && python scripts/envtool.py --setup"
```

```powershell
# Only Docker: Windows (PowerShell)
docker run --rm -it -v "${PWD}:/repo" -w /repo python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check pyyaml==6.0.3 && python scripts/envtool.py --setup"
```

When it asks which release to pull, give this bundle's tag. The compose file pins every image by
digest, so it runs exactly the images of this release either way.

### 2. Add certificates (only when nginx serves HTTPS itself)

If you chose that nginx terminates HTTPS, put the certificate chain and its private key in
`src/nginx/certs/` as `fullchain.pem` and `privkey.pem`. nginx refuses to start without them.
With the plugin platform on, also add the wildcard certificate for the plugins' parent domain
(for example `*.plugins.example.com`) as `plugins-fullchain.pem` and `plugins-privkey.pem`; see
`docs/plugins/operator/enable-plugins.md` in the EpicStaff repository at this release's tag.

### 3. Create the external volumes and network

Compose expects these to exist. If `INSTANCE_PREFIX` in `src/.env` is not empty, put its value in
front of each volume name (for example `branch-crew_pgdata`).

```bash
docker volume create sandbox_venvs
docker volume create crew_pgdata
docker volume create media_data
docker volume create opensearch_data
docker volume create storage_data
docker network create mcp-network
```

The same commands work in PowerShell. `docker compose down -v` leaves these volumes alone; it
still deletes the project's other volumes, among them the chat database (`chat_pgdata`), the
plugin databases (`plugins_pgdata`), the plugin node's data (`es_plugins_data`), the approved
plugins' web files (`plugin_spa`) and the audit export files (`auditor_data`). Stop the stack
with plain `docker compose down`.

### 4. Start

```bash
cd src
docker compose up -d
```

Docker pulls each image by the digest pinned in `docker-compose.yaml`: the EpicStaff images from
`ghcr.io/epicstaff`, the others from Docker Hub, unless `IMAGE_REGISTRY` and
`THIRD_PARTY_IMAGE_REGISTRY` in `src/.env` name a registry of your own
([INSTALL-NO-INTERNET.md](INSTALL-NO-INTERNET.md)). Nothing is built. Open the public URL you
gave the setup tool.

## Upgrading to a newer release

Each release unpacks into its own `epicstaff-<tag>/` folder, and the setup tool keeps your
credentials only when it finds your existing `src/.env`.

1. Back up `src/.env` and your volumes. Migrations change the database on start, and there is no
   downgrade path.
2. Download the new bundle, verify it as described in
   [How to verify a release](https://github.com/EpicStaff/EpicStaff/wiki/How-to-Verify-a-Release),
   then unpack it next to the old one.
3. Copy your configuration into the new folder:

   ```bash
   cp epicstaff-<old-tag>/src/.env epicstaff-<new-tag>/src/.env
   cp -r epicstaff-<old-tag>/src/nginx/certs/. epicstaff-<new-tag>/src/nginx/certs/
   ```

   ```powershell
   Copy-Item epicstaff-<old-tag>/src/.env epicstaff-<new-tag>/src/.env
   Copy-Item epicstaff-<old-tag>/src/nginx/certs/* epicstaff-<new-tag>/src/nginx/certs/
   ```

4. In the new folder, run the setup tool again (step 1 of Install). It keeps the credentials and
   offers the settings the new release added.
5. **Only when `docker volume ls` lists `src_rustfs_data` but no `storage_data`** (releases up
   to v1.7.x): the stored files (Storage files, knowledge collection documents, avatars, plugin
   packages) are still in the project volume `src_rustfs_data`, and
   this release mounts the external volume `storage_data`. Read `<COMPOSE_PROJECT_NAME>_rustfs_data`
   for `src_rustfs_data` if `src/.env` sets one, and put your `INSTANCE_PREFIX` in front of
   `storage_data` if you set one. Stop the old stack from the old release's folder with plain
   `docker compose down` (`cd epicstaff-<old-tag>/src`; never `-v`, which deletes the stored
   files), then copy the files over:

   ```bash
   docker volume create storage_data
   docker run --rm -v src_rustfs_data:/from:ro -v storage_data:/to python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db cp -a /from/. /to/
   ```

   The same commands work in PowerShell. If the copy prints an error, the old stack was probably
   still running: stop it, run `docker volume rm storage_data` and `docker volume create
   storage_data`, and copy again. Copy only into an empty volume: a volume the new release has
   already used is merged without a message, and the old copy of a file replaces a newer one.
   `cp -a` keeps every file's owner, permissions and timestamps, and the old volume stays as it
   was: remove it with `docker volume rm src_rustfs_data` once Storage files and knowledge
   documents open in the new release.
6. Start from the new folder:

   ```bash
   cd epicstaff-<new-tag>/src
   docker compose up -d
   ```

Three things break an upgrade:

- **Running the setup tool without the copied `src/.env`.** It then generates new credentials,
  and the existing databases reject them.
- **Starting compose from a folder not named `src`.** Unless `COMPOSE_PROJECT_NAME` is set in
  `src/.env`, compose names the project after the folder, and the volumes it created itself
  (redis, chat and plugin databases) carry over only under the same project name.
- **Skipping step 5 when it applies.** `docker compose up` then stops because the volume
  `storage_data` does not exist. Creating it without the copy starts the new release on empty
  storage: Storage and knowledge collections list files that cannot be opened. To recover when
  nothing was uploaded since, stop the stack, run `docker volume rm storage_data` and do step 5.
  If files were uploaded since, download them from Storage first and upload them again after
  the copy.
