#!/bin/sh
# Installs EpicStaff with development settings on this computer and starts it:
#   curl -fsSL https://raw.githubusercontent.com/EpicStaff/EpicStaff/main/scripts/install.sh | sh
# Clones the repository into ./EpicStaff, writes src/.env with the setup tool,
# creates the external volumes and network, then builds and starts every service.
# For a server, use the production steps in the wiki instead.
set -eu

# The body is one function, called on the last line: a download cut short runs nothing.
install_epicstaff() {
    for command in git docker; do
        if ! command -v "$command" >/dev/null 2>&1; then
            echo "EpicStaff needs $command. Install it, then run this command again." >&2
            exit 1
        fi
    done
    if [ -e EpicStaff ]; then
        echo "./EpicStaff already exists. Run this command from another folder, or remove it." >&2
        exit 1
    fi
    # A new src/.env gets new database passwords, which the database of an earlier install rejects.
    if docker volume inspect crew_pgdata >/dev/null 2>&1; then
        cat >&2 <<'MESSAGE'
The Docker volume crew_pgdata already exists: EpicStaff was installed on this computer before.
A new install makes new database passwords, and that database does not accept them.
- To keep the data, start the earlier install with its own src/.env (cd <folder>/src && docker compose up -d).
- To start from zero, delete the old data first. This cannot be undone:
  docker volume rm crew_pgdata sandbox_venvs media_data opensearch_data storage_data
MESSAGE
        exit 1
    fi

    git clone -b main https://github.com/EpicStaff/EpicStaff.git
    cd EpicStaff

    # The setup tool asks questions: read the answers from the terminal, because
    # stdin is the downloaded script when it runs as `curl … | sh`.
    docker run --rm -it --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/repo" -w /repo \
        python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db \
        sh -c "pip install -q --user --disable-pip-version-check pyyaml==6.0.3 && python scripts/envtool.py --setup --dev" \
        </dev/tty

    for volume in sandbox_venvs crew_pgdata media_data opensearch_data storage_data; do
        docker volume create "$volume" >/dev/null
    done
    docker network inspect mcp-network >/dev/null 2>&1 || docker network create mcp-network >/dev/null

    cd src
    docker compose up --build
}

install_epicstaff
