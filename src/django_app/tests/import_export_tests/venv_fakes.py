"""The sandbox service, as far as import/export of virtual environments can see it.

The environment itself lives in the sandbox and only its binding lives here, so the
sandbox is the external boundary these tests replace. Shared by every test that
exports or imports an environment; the `sandbox` fixture in `conftest.py` patches it in.
"""

import json

import httpx
from packaging.utils import canonicalize_name
from foundation.transport.http.errors import ClientConflictError, ClientValidationError
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding

# Both the strategy and the rollback reach the sandbox through the same service.
SANDBOX_CLIENT = "proxies.sandbox.services.VenvService.client_class"
LIBRARY_CLIENT = "proxies.sandbox.services.CustomLibraryService.client_class"


def sandbox_refusal(detail: str) -> ClientValidationError:
    """A 400 in the sandbox's error envelope, raised the way the transport raises it."""
    body = json.dumps(
        {
            "type": "client_error",
            "errors": [{"code": "value_error", "detail": detail, "attr": "libs.0"}],
        }
    )
    return ClientValidationError(body, response=httpx.Response(400, text=body))


class FakeSandbox:
    """Holds the environments it was told about, hands out ids of its own, and
    records every create request and removal: one shows that nothing started
    building, the other that a rollback cleaned up."""

    def __init__(self, venvs: dict | None = None):
        self.venvs = dict(venvs or {})
        # Every payload it was asked to create, the refused ones included.
        self.create_requests: list[dict] = []
        self.removed: list[str] = []
        # Venv name -> what the sandbox says when it refuses to create it.
        self.refusals: dict[str, str] = {}
        self._next_id = 9000

    def __call__(self, *args, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def create(self, data: dict) -> dict:
        self.create_requests.append(data)
        refusal = self.refusals.get(data["name"])
        if refusal is not None:
            raise sandbox_refusal(refusal)
        self._next_id += 1
        venv = {
            "id": self._next_id,
            "name": data["name"],
            "libs": data["libs"],
            "status": "declared",
            "scope": data.get("scope"),
        }
        self.venvs[self._next_id] = venv
        return venv

    def retrieve(self, venv_id: str) -> dict:
        return self.venvs[int(venv_id)]

    def update(self, venv_id: str, data: dict) -> dict:
        self.venvs[int(venv_id)].update(data)
        return self.venvs[int(venv_id)]

    def list(self, *, ids, search=None, order=None, limit=None, offset=None) -> dict:
        wanted = {int(venv_id) for venv_id in ids}
        return {"result": [v for key, v in self.venvs.items() if key in wanted]}

    def remove(self, venv_id: str) -> None:
        self.removed.append(venv_id)

    def stop_build(self, venv_id: str) -> dict:
        venv = self.venvs[int(venv_id)]
        if venv.get("status") in ("declared", "waiting"):
            venv["status"] = "stopped"
        return venv


def upstream_venv(sandbox, org, *, name="scraper-venv", libs=None, status="completed", venv_id):
    """An environment the sandbox already has, bound to `org`.

    `venv_id` is the id the sandbox knows the environment under and is deliberately
    never the binding's pk: confusing the two would run code in the wrong environment.
    """
    sandbox.venvs[venv_id] = {
        "id": venv_id,
        "name": name,
        "libs": libs if libs is not None else [{"name": "httpx", "specification": ">=0.28"}],
        "status": status,
    }
    return SandboxVenvBinding.objects.create(org_id=org.id, resource_id=str(venv_id))


class FakeLibrarySandbox:
    """The sandbox's custom libraries and their versions (wheels), with each wheel's bytes."""

    def __init__(self):
        self.libraries: dict[int, dict] = {}
        # Library id -> its versions as the sandbox lists them, plus the wheel's `content`.
        self.wheels: dict[int, list[dict]] = {}
        # Every upload, as (library id, wheel filename), and every removal of a library.
        self.uploads: list[tuple[int, str]] = []
        self.removed: list[str] = []
        # Wheel ids whose file the sandbox's object store no longer holds.
        self.missing_files: set[int] = set()
        self._next_id = 8000

    def __call__(self, *args, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def list(self, *, ids, search=None, order=None, limit=None, offset=None) -> dict:
        wanted = {int(library_id) for library_id in ids}
        return {"result": [library for key, library in self.libraries.items() if key in wanted]}

    def retrieve(self, library_id: str) -> dict:
        return self.libraries[int(library_id)]

    def list_wheels(self, library_id: str) -> "list[dict]":
        return list(self.wheels.get(int(library_id), []))

    def download_wheel(self, library_id: str, wheel_id: str) -> tuple[bytes, str | None]:
        if int(wheel_id) in self.missing_files:
            raise wheel_file_missing()
        [wheel] = [w for w in self.wheels[int(library_id)] if str(w["id"]) == str(wheel_id)]
        return wheel["content"], f'attachment; filename="{wheel["wheel_filename"]}"'

    def create(self, file, scope: str | None = None) -> dict:
        """Name the library off the wheel's filename, the way the sandbox does."""
        self._next_id += 1
        library = {"id": self._next_id, "name": canonicalize_name(file.name.split("-")[0])}
        self.libraries[self._next_id] = library
        self.upload_wheel(str(self._next_id), file)
        return library

    def upload_wheel(self, library_id: str, file) -> dict:
        self._next_id += 1
        version = file.name.split("-")[1]
        wheel = {
            "id": self._next_id,
            "version": version,
            "status": "completed",
            "wheel_filename": file.name,
            "content": file.read(),
        }
        self.wheels.setdefault(int(library_id), []).append(wheel)
        self.uploads.append((int(library_id), file.name))
        return wheel

    def remove(self, library_id: str) -> None:
        self.removed.append(f"library:{library_id}")


def wheel_file_missing() -> ClientConflictError:
    """The sandbox's 409 for a built version whose file is gone from its object store."""
    body = json.dumps(
        {
            "type": "client_error",
            "errors": [
                {
                    "code": "wheel_file_missing",
                    "detail": (
                        "This version's wheel file is missing from storage, so it can't be "
                        "downloaded."
                    ),
                    "attr": None,
                    "context": None,
                }
            ],
        }
    )
    return ClientConflictError(body, response=httpx.Response(409, text=body))


def upstream_library(library_sandbox, org, *, name="acme-core", library_id):
    """A custom library the sandbox already has, bound to `org`.

    `library_id` is the sandbox's id and is deliberately never the binding's pk.
    """
    library_sandbox.libraries[library_id] = {"id": library_id, "name": name}
    return SandboxCustomLibraryBinding.objects.create(org_id=org.id, resource_id=str(library_id))


def upstream_wheel(library_sandbox, library_id, version, *, status="completed", wheel_id):
    """One version of a library the sandbox already has. Its bytes name the version."""
    filename = f"acme_core-{version}-py3-none-any.whl"
    wheel = {
        "id": wheel_id,
        "version": version,
        "status": status,
        "wheel_filename": filename if status == "completed" else None,
        "content": f"wheel {library_id} {version}".encode(),
    }
    library_sandbox.wheels.setdefault(library_id, []).append(wheel)
    return wheel
