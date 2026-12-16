# Installs EpicStaff with development settings on this computer and starts it:
#   irm https://raw.githubusercontent.com/EpicStaff/EpicStaff/main/scripts/install.ps1 | iex
# Clones the repository into .\EpicStaff, writes src/.env with the setup tool,
# creates the external volumes and network, then builds and starts every service.
# For a server, use the production steps in the wiki instead.

# The body is one function, called on the last line: a download cut short runs nothing.
function Install-EpicStaff {
    $ErrorActionPreference = 'Stop'

    # Native commands do not throw on a non-zero exit code in Windows PowerShell 5.1.
    function Invoke-Checked([scriptblock] $Command) {
        & $Command
        if ($LASTEXITCODE -ne 0) { throw "Command failed with exit code ${LASTEXITCODE}: $Command" }
    }

    foreach ($command in 'git', 'docker') {
        if (-not (Get-Command $command -ErrorAction SilentlyContinue)) {
            throw "EpicStaff needs $command. Install it, then run this command again."
        }
    }
    if (Test-Path EpicStaff) {
        throw '.\EpicStaff already exists. Run this command from another folder, or remove it.'
    }
    # A new src/.env gets new database passwords, which the database of an earlier install rejects.
    $existingVolume = docker volume ls --filter 'name=^crew_pgdata$' --format '{{.Name}}'
    if ($existingVolume) {
        throw @'
The Docker volume crew_pgdata already exists: EpicStaff was installed on this computer before.
A new install makes new database passwords, and that database does not accept them.
- To keep the data, start the earlier install with its own src/.env (cd <folder>\src; docker compose up -d).
- To start from zero, delete the old data first. This cannot be undone:
  docker volume rm crew_pgdata sandbox_venvs media_data opensearch_data storage_data
'@
    }

    Invoke-Checked { git clone -b main https://github.com/EpicStaff/EpicStaff.git }
    Push-Location EpicStaff
    try {
        Invoke-Checked {
            docker run --rm -it -v "${PWD}:/repo" -w /repo python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db `
                sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check pyyaml==6.0.3 && python scripts/envtool.py --setup --dev"
        }

        foreach ($volume in 'sandbox_venvs', 'crew_pgdata', 'media_data', 'opensearch_data', 'storage_data') {
            Invoke-Checked { docker volume create $volume | Out-Null }
        }
        # No stderr redirect here: Windows PowerShell 5.1 turns redirected native stderr into a terminating error.
        $network = docker network ls --filter 'name=^mcp-network$' --format '{{.Name}}'
        if (-not $network) { Invoke-Checked { docker network create mcp-network | Out-Null } }

        Set-Location src
        Invoke-Checked { docker compose up --build }
    }
    finally {
        Pop-Location
    }
}

Install-EpicStaff
