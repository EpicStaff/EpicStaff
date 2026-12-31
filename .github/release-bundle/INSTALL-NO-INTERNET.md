# Installing EpicStaff on a host with no internet access

Use this page when the host that runs EpicStaff cannot reach `ghcr.io` or Docker Hub. You copy
every image of this release into a container registry of your own, by digest, and tell the stack
to pull from that registry with two settings in `src/.env`. You do not edit any file of this
folder.

Read [INSTALL.md](INSTALL.md) first: this page only adds steps to it.

## What you need

- **A registry the host can pull from**, for example `registry.example.internal:5000`, and an
  account that may push to it. If your registry needs projects or repositories created before
  a push (Harbor, Nexus, Artifactory), create them first.
- **A machine with internet access that can push to that registry** (the copying machine), with
  Docker on it. It runs `crane` v0.22.1 from its container image, so nothing is installed;
  `crane` copies an image without changing its digest. The copying machine must reach:
  - `ghcr.io` (the EpicStaff images);
  - `registry-1.docker.io` and `auth.docker.io` (Docker Hub, the other images);
  - `gcr.io` (the `crane` image);
  - `pypi.org` and `files.pythonhosted.org` (one Python package, see step 2).
- **This folder on both machines.** Download the bundle on the copying machine, verify it as
  described in [How to verify a release](https://github.com/EpicStaff/EpicStaff/wiki/How-to-Verify-a-Release),
  unpack it there, and carry the same folder to the host.

If no machine reaches both the internet and your registry, see
[Carrying the images on a disk](#carrying-the-images-on-a-disk).

The commands below come in two forms: `bash` for Linux, macOS and WSL on Windows, and
`powershell` for Windows. The section on carrying images on a disk has `bash` only.

## What this page does not cover

- **Network calls the services make while they run.** This page only gets the images to the
  host. Features that call an outside service do not work unless the host can reach it:
  LLM, embedding, transcription and voice providers, tools that fetch web pages, Python libraries
  a Python node or tool installs into its venv, plugin markets, and messaging triggers such as
  Telegram. `docs/backend-runtime-fetch-audit.md` in the EpicStaff repository, at this release's
  tag, lists what the services fetch on their own.
- **Images built from the Dockerfiles** (`docker compose up --build` in a clone of the source).
  A build downloads base images and packages. This page covers the images this release pulls,
  which are built already.
- **Checking image signatures.** Do it on the copying machine, against `ghcr.io`, before you copy
  (see [How to verify a release](https://github.com/EpicStaff/EpicStaff/wiki/How-to-Verify-a-Release)).
  The copy keeps every digest, so the images in your registry are the ones you checked.

## 1. The images

`images.txt` in this folder lists every image `src/docker-compose.yaml` pulls. It is written from
that compose file when the release is built, so it always matches it. Each line has three fields:

```text
IMAGE_REGISTRY django_app:<release tag>@sha256:<digest> django_app,django_jobs,volume-permissions
THIRD_PARTY_IMAGE_REGISTRY library/redis:8.10.3@sha256:<digest> redis
```

1. The setting that names the image's registry: `IMAGE_REGISTRY` for the EpicStaff images
   (published at `ghcr.io/epicstaff`), `THIRD_PARTY_IMAGE_REGISTRY` for the others (published on
   Docker Hub, `docker.io`).
2. The image's path under that registry, with its tag and digest. Compose pulls by the digest;
   the tag only names the copy in your registry.
3. The services that run it.

The images, at the time this page was written (`images.txt` is the exact list of this release):

| Image | Services | Needed when |
|---|---|---|
| `ghcr.io/epicstaff/django_app` | django_app, django_jobs, volume-permissions | always |
| `ghcr.io/epicstaff/frontend` | frontend | always |
| `ghcr.io/epicstaff/crew` | crew | always |
| `ghcr.io/epicstaff/crewdb` | crewdb | always |
| `ghcr.io/epicstaff/agent` | agent | always |
| `ghcr.io/epicstaff/manager` | manager | always |
| `ghcr.io/epicstaff/webhook` | webhook | always |
| `ghcr.io/epicstaff/knowledge_new` | knowledge_new | always |
| `ghcr.io/epicstaff/sandbox_new` | sandbox_new | always |
| `ghcr.io/epicstaff/sandbox_worker` | sandbox_worker | always |
| `ghcr.io/epicstaff/chat` | chat | profile `chat` |
| `ghcr.io/epicstaff/auditor` | auditor | profile `auditor` |
| `ghcr.io/epicstaff/es_plugins` | es_plugins | profile `plugins` |
| `ghcr.io/epicstaff/plugins_egress` | plugins_egress | profile `plugins` |
| `ghcr.io/epicstaff/realtime` | realtime | profile `realtime` |
| `docker.io/library/nginx` | epicstaff-nginx | always |
| `docker.io/library/redis` | redis | always |
| `docker.io/rustfs/rustfs` | storage | always |
| `docker.io/curlimages/curl` | storage-init | always |
| `docker.io/library/postgres` (tag `15`) | chatdb | profile `chat` |
| `docker.io/library/postgres` (tag `17.11`) | plugins_db | profile `plugins` |
| `docker.io/opensearchproject/opensearch` | opensearch | profile `auditor` |
| `docker.io/axllent/mailpit` | mailpit | profile `dev` (development only) |
| `docker.io/prom/prometheus` | prometheus | profile `monitoring` |
| `docker.io/grafana/grafana` | grafana | profile `monitoring` |
| `docker.io/burningalchemist/sql_exporter` | crewdb_exporter, chatdb_exporter | profile `monitoring` |
| `docker.io/oliver006/redis_exporter` | redis_exporter | profile `monitoring` |
| `docker.io/prometheuscommunity/elasticsearch-exporter` | opensearch_exporter | profile `monitoring` |
| `docker.io/prom/node-exporter` | node_exporter | profile `monitoring` |

One more image is not in the compose file: the Python image. INSTALL.md uses it to run the setup
tool and, in an upgrade, to copy the stored files. The commands below copy it with the others:
`docker.io/library/python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db`.

Copy them all, the optional ones included, so you do not need to copy again when you turn a
feature on later.

## 2. Copy the images (on the copying machine)

Run these commands from this folder. Each copy takes every platform of an image (amd64, arm64,
...) so that its digest stays the same; expect several gigabytes in total.

**Set up.** Replace the values at the top with yours. `IMAGE_REGISTRY` and
`THIRD_PARTY_IMAGE_REGISTRY` are where the images go, and the same two values go into `src/.env`
on the host in step 3.

```bash
REGISTRY_HOST=registry.example.internal:5000
REGISTRY_USER=epicstaff-push
IMAGE_REGISTRY=$REGISTRY_HOST/epicstaff
THIRD_PARTY_IMAGE_REGISTRY=$REGISTRY_HOST/dockerhub

crane_image=gcr.io/go-containerregistry/crane:v0.22.1@sha256:1f968817b95790bed063f71175aa6b8ff879fa17064020415f3e18bb6e6a36e1
crane() {
  docker run --rm -i --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work -e DOCKER_CONFIG=/work/crane-auth \
    "$crane_image" "$@"
}
python_image="THIRD_PARTY_IMAGE_REGISTRY library/python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db setup-tool"
mkdir -p crane-auth
```

```powershell
$REGISTRY_HOST = "registry.example.internal:5000"
$REGISTRY_USER = "epicstaff-push"
$IMAGE_REGISTRY = "$REGISTRY_HOST/epicstaff"
$THIRD_PARTY_IMAGE_REGISTRY = "$REGISTRY_HOST/dockerhub"

$crane_image = "gcr.io/go-containerregistry/crane:v0.22.1@sha256:1f968817b95790bed063f71175aa6b8ff879fa17064020415f3e18bb6e6a36e1"
function crane {
  $input | docker run --rm -i -v "${PWD}:/work" -w /work -e DOCKER_CONFIG=/work/crane-auth `
    $crane_image @args
}
$python_image = "THIRD_PARTY_IMAGE_REGISTRY library/python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db setup-tool"
New-Item -ItemType Directory -Force crane-auth | Out-Null
```

**When your registry needs something extra**, change the `crane` line of the setup:

- **Plain HTTP:** add `--insecure` right after the crane image: `"$crane_image" --insecure "$@"`
  in bash, `$crane_image --insecure @args` in PowerShell. This also turns off the
  certificate check for `ghcr.io` and Docker Hub during the copy; the digest check below still
  proves that every image arrived unchanged.
- **A certificate from your own certificate authority:** mount the CA certificate and add its
  folder to the trusted ones: add `-v /path/to/ca.crt:/extra-ca/ca.crt:ro -e SSL_CERT_DIR=/extra-ca`
  before the crane image (in PowerShell, `-v C:\path\to\ca.crt:/extra-ca/ca.crt:ro`). The public
  certificates stay trusted.

**Log in (only when the registry needs a login to push).** The password is read from the
terminal and passed on standard input, so it is not shown and not on any command line.

```bash
read -rs -p "Password for $REGISTRY_USER: " password && echo
printf '%s' "$password" | crane auth login "$REGISTRY_HOST" -u "$REGISTRY_USER" --password-stdin
unset password
```

```powershell
$password = Read-Host -AsSecureString "Password for $REGISTRY_USER"
[System.Net.NetworkCredential]::new("", $password).Password | crane auth login $REGISTRY_HOST -u $REGISTRY_USER --password-stdin
Remove-Variable password
```

Docker Hub allows a limited number of anonymous pulls. If the copy stops with
`429 Too Many Requests` or `toomanyrequests`, log in to Docker Hub the same way, with
`docker.io` as the registry and your Docker Hub user, and run the copy again: images that were
copied already are skipped quickly.

**Copy.** The loop copies every image of `images.txt` and the Python image, then checks that the
copy in your registry has exactly the digest in the list. It stops at the first image that fails,
and prints which one.

```bash
( { cat images.txt; echo "$python_image"; } | while read -r variable path services; do
  case "$variable" in
    IMAGE_REGISTRY) source=ghcr.io/epicstaff target=$IMAGE_REGISTRY ;;
    THIRD_PARTY_IMAGE_REGISTRY) source=docker.io target=$THIRD_PARTY_IMAGE_REGISTRY ;;
    *) echo "unknown registry setting: $variable" >&2; exit 1 ;;
  esac
  echo "copying $path ($services)"
  crane copy "$source/$path" "$target/${path%@*}" < /dev/null || { echo "copy of $path failed" >&2; exit 1; }
  copied=$(crane digest "$target/${path%@*}" < /dev/null) || { echo "cannot read $path back" >&2; exit 1; }
  [ "$copied" = "${path#*@}" ] || { echo "$path arrived as $copied" >&2; exit 1; }
done ) && echo "all images copied"
```

```powershell
foreach ($line in @(Get-Content images.txt) + $python_image) {
  $variable, $path, $services = $line -split ' '
  switch ($variable) {
    "IMAGE_REGISTRY" { $source = "ghcr.io/epicstaff"; $target = $IMAGE_REGISTRY }
    "THIRD_PARTY_IMAGE_REGISTRY" { $source = "docker.io"; $target = $THIRD_PARTY_IMAGE_REGISTRY }
    default { throw "unknown registry setting: $variable" }
  }
  $name, $digest = $path -split '@'
  Write-Host "copying $path ($services)"
  crane copy "$source/$path" "$target/$name"
  if ($LASTEXITCODE -ne 0) { throw "copy of $path failed" }
  $copied = crane digest "$target/$name"
  if ($LASTEXITCODE -ne 0) { throw "cannot read $path back" }
  if ($copied -ne $digest) { throw "$path arrived as $copied" }
}
Write-Host "all images copied"
```

Each image is copied whole, byte for byte. Delete `crane-auth/` when you are done: it holds the
registry login.

The EpicStaff images keep their path (`<IMAGE_REGISTRY>/django_app`), the others their Docker Hub
path (`<THIRD_PARTY_IMAGE_REGISTRY>/library/postgres`). Compose asks for exactly these paths, so
do not rename them.

### The setup tool's Python package

The setup tool needs PyYAML, which `pip` cannot download on the host. Download its wheel on the
copying machine and carry the `wheels` folder to the host, next to this folder. Pick the host's
CPU: `manylinux2014_x86_64` for amd64 (x86-64), `manylinux2014_aarch64` for arm64.

```bash
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD/../wheels:/wheels" \
  python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db \
  pip download -q --disable-pip-version-check --only-binary=:all: --platform manylinux2014_x86_64 \
  --python-version 3.12 --dest /wheels pyyaml==6.0.3
```

```powershell
docker run --rm -v "${PWD}/../wheels:/wheels" python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db pip download -q --disable-pip-version-check --only-binary=:all: --platform manylinux2014_x86_64 --python-version 3.12 --dest /wheels pyyaml==6.0.3
```

A host with Python 3.12 on it needs the wheel for its own system instead: run
`pip download --only-binary=:all: --dest wheels pyyaml==6.0.3` on a machine with the same
operating system and CPU.

## 3. Install on the host

Follow [INSTALL.md](INSTALL.md), with these changes.

**First, let Docker on the host reach your registry.** If the registry needs a login to pull, run
`docker login registry.example.internal:5000`. If it serves plain HTTP, add it to
`insecure-registries` in the Docker daemon's settings (`/etc/docker/daemon.json` on Linux) and
restart Docker. If its certificate comes from your own certificate authority, put the CA
certificate in `/etc/docker/certs.d/registry.example.internal:5000/ca.crt` on Linux, or in the
system's trusted certificates with Docker Desktop.

**Step 1, writing `src/.env`.** Run the setup tool from the Python image in your registry, and
install PyYAML from the `wheels` folder:

```bash
THIRD_PARTY_IMAGE_REGISTRY=registry.example.internal:5000/dockerhub
docker run --rm -it --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/repo" -v "$PWD/../wheels:/wheels:ro" -w /repo \
  "$THIRD_PARTY_IMAGE_REGISTRY/library/python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db" \
  sh -c "pip install -q --user --disable-pip-version-check --no-index --find-links /wheels pyyaml==6.0.3 && python scripts/envtool.py --setup"
```

```powershell
$THIRD_PARTY_IMAGE_REGISTRY = "registry.example.internal:5000/dockerhub"
docker run --rm -it -v "${PWD}:/repo" -v "${PWD}/../wheels:/wheels:ro" -w /repo "$THIRD_PARTY_IMAGE_REGISTRY/library/python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db" sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check --no-index --find-links /wheels pyyaml==6.0.3 && python scripts/envtool.py --setup"
```

With Python 3.12 on the host instead: `pip install --no-index --find-links ../wheels pyyaml==6.0.3`,
then `python scripts/envtool.py --setup`.

**Then point the stack at your registry.** Open `src/.env` (the setup tool wrote it; it is not
part of the bundle) and set the two settings to the values you copied to:

```text
IMAGE_REGISTRY=registry.example.internal:5000/epicstaff
THIRD_PARTY_IMAGE_REGISTRY=registry.example.internal:5000/dockerhub
```

**Steps 2 and 3** (certificates, volumes and network) are unchanged.

**Step 4, starting.** Before you start, check that every image comes from your registry:

```bash
cd src
docker compose config --images
docker compose up -d
```

Every line of `config --images` starts with one of your two registry values. `docker compose up`
pulls each image by its digest; an image that is missing from your registry stops it with
`manifest unknown` or `not found`, naming the image: copy that one and start again.

## Upgrading

1. On the copying machine, download, verify and unpack the new release, and run step 2 of this
   page from the new release's folder, with its `images.txt`. Carry the new folder to the host.
2. On the host, follow "Upgrading to a newer release" in INSTALL.md, with these changes:
   - **Its step 4, the setup tool:** run the command of step 3 of this page, from the new folder.
     The `wheels` folder must still be next to it.
   - **Its step 5, the storage copy:** write
     `"$THIRD_PARTY_IMAGE_REGISTRY/library/python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db"`
     where INSTALL.md writes the Python image.
3. Before you start, run `docker compose config --images` in the new folder's `src` and check
   that every line starts with one of your two registry values. The copied `src/.env` keeps both
   settings, but if you chose to start over in the setup tool, it wrote the defaults
   (`ghcr.io/epicstaff` and `docker.io`) back: set the two settings again.

## Carrying the images on a disk

When no machine reaches both the internet and your registry, save the images to a folder on the
copying machine, carry it, and push them from a machine inside your network. `crane` saves each
image whole, every platform, in a folder named after its digest. These commands need `bash`
(on Windows, use WSL).

On the copying machine, from this folder, run the **Set up** block of step 2 first (the registry
values are not used yet), then:

```bash
mkdir -p image-archive
( { cat images.txt; echo "$python_image"; } | while read -r variable path services; do
  case "$variable" in
    IMAGE_REGISTRY) source=ghcr.io/epicstaff ;;
    THIRD_PARTY_IMAGE_REGISTRY) source=docker.io ;;
    *) echo "unknown registry setting: $variable" >&2; exit 1 ;;
  esac
  echo "saving $path ($services)"
  crane pull --format=oci "$source/$path" "image-archive/${path#*@sha256:}" < /dev/null \
    || { echo "saving $path failed" >&2; exit 1; }
done ) && echo "all images saved"

docker pull "$crane_image"
docker tag "$crane_image" epicstaff-crane:v0.22.1
docker save -o crane-image.tar epicstaff-crane:v0.22.1
```

`crane` is saved under the local name `epicstaff-crane:v0.22.1`: an image saved by its digest
alone has no name after `docker load`, and Docker would then try to download it again.

Carry this folder (with `image-archive/` and `crane-image.tar` in it) and the `wheels` folder
(step 2) to a machine that reaches your registry. There, from this folder, run the **Set up**
block of step 2 again with your registry values, then point it at the carried `crane`, log in
as in step 2 if needed, and push:

```bash
docker load -i crane-image.tar
crane_image=epicstaff-crane:v0.22.1

( { cat images.txt; echo "$python_image"; } | while read -r variable path services; do
  case "$variable" in
    IMAGE_REGISTRY) target=$IMAGE_REGISTRY ;;
    THIRD_PARTY_IMAGE_REGISTRY) target=$THIRD_PARTY_IMAGE_REGISTRY ;;
    *) echo "unknown registry setting: $variable" >&2; exit 1 ;;
  esac
  echo "pushing $path ($services)"
  pushed=$(crane push "image-archive/${path#*@sha256:}" "$target/${path%@*}" < /dev/null) \
    || { echo "pushing $path failed" >&2; exit 1; }
  [ "${pushed#*@}" = "${path#*@}" ] || { echo "$path arrived as $pushed" >&2; exit 1; }
done ) && echo "all images pushed"
```

Write `push` without `--index`: with it, crane wraps the image in a new index, whose digest is not
the one compose asks for. Then carry this folder and `wheels` on to the host and go on with
step 3.
