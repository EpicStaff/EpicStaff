"""An httpx MockTransport that behaves like the Django endpoints the chat service calls."""

import json
import os
import re
from collections.abc import Callable

import httpx
from foundation.cryptographer import FernetRotatedCryptographer

SEALED_VALUE_PATH = "/api/internal/secrets/sealed-value/"
# What EpicStaff seals with, spelled out: a chat setting that drifts from it fails the tests.
TRANSPORT_HKDF_INFO = b"epicstaff.secrets.transport.v1"


def seal(value: str, transport_key: str | None = None) -> str:
    """Encrypt a secret's value for the way to another service, as EpicStaff does.

    `transport_key` stands for another key than the one the chat is configured with.
    """
    key = transport_key or os.environ["SECRETS_TRANSPORT_KEY"]
    return FernetRotatedCryptographer(key, hkdf_info=TRANSPORT_HKDF_INFO).encrypt(value)


def _is_id(value: object) -> bool:
    return type(value) is int and value >= 1


class FakeDjango:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.graphs: dict[int, dict] = {}          # graph_id -> {"org_id", "start_variables", "output_map"}
        self.sessions: dict[int, dict] = {}        # session_id -> {"org_id", "status", "token_usage"}
        self.messages: dict[int, list] = {}        # session_id -> graph-session-messages results
        self.users: dict[str, dict] = {}           # jwt -> introspect answer
        self.permissions: dict[tuple[str, int], object] = {}  # (jwt, org_id) -> "*" | {"chats": [...]}
        self.hidden_graphs: dict[str, set[int]] = {}  # jwt -> graph ids its role's per-flow access hides (404)
        self.stopped: list[int] = []
        self.next_session_id = 100
        self.run_session_response: tuple[int, dict] | None = None  # force a status/body
        # Start the session, then time out before the answer: the outcome the chat cannot see.
        self.lose_run_session_response = False
        # An EpicStaff release from before introspection carried the user's display name.
        self.introspect_omits_display_name = False
        self.introspect_status: int | None = 200  # None: EpicStaff unreachable; another status: it fails
        self.user_actions: list[dict] = []         # bodies EpicStaff recorded in its user-action audit trail
        self.user_action_status: int | None = 204  # None: EpicStaff unreachable; another status: it refuses the record
        self.secrets: dict[int, dict] = {}         # secret_id -> {"org_id", "value"}: live secrets only
        self.sealed_values: list[str] = []         # every sealed value handed out, in order
        # Replaces the sealed-value answer: a function of the request returning a response (may be
        # async, may raise an httpx error).
        self.respond_sealed_value: Callable | None = None

    @property
    def started_runs(self) -> list[dict]:
        """The body of every run-session call, in order: what each started run was given."""
        return [json.loads(request.content) for request in self.requests if request.url.path == "/api/run-session/"]

    @property
    def sealed_value_requests(self) -> list[httpx.Request]:
        """Every request for a secret's sealed value, in order."""
        return [request for request in self.requests if request.url.path == SEALED_VALUE_PATH]

    def add_secret(self, value: str, org_id: int = 1) -> int:
        """The id of the org's secret holding `value`, created on the first call for it."""
        for secret_id, secret in self.secrets.items():
            if secret == {"org_id": org_id, "value": value}:
                return secret_id
        secret_id = max(self.secrets, default=300) + 1
        self.secrets[secret_id] = {"org_id": org_id, "value": value}
        return secret_id

    def _sealed_value(self, request: httpx.Request):
        """The checks in EpicStaff's order: credential, body, token, membership, secrets:use, secret."""
        if request.headers.get("X-Api-Key") is None:
            return httpx.Response(403, json={"detail": "This endpoint requires system API key authentication."})
        body = json.loads(request.content)
        if not isinstance(body.get("token"), str) or not _is_id(body.get("org_id")) or not _is_id(body.get("secret_id")):
            return httpx.Response(400, json={"code": "validation_error"})
        user = self.users.get(body["token"], {})
        if not user.get("active"):
            return httpx.Response(401, json={"code": "invalid_token"})
        if not user.get("is_superadmin") and body["org_id"] not in user["org_ids"]:
            return httpx.Response(404, json={"code": "not_found"})
        permissions = self.permissions.get((body["token"], body["org_id"])) or {}
        if permissions != "*" and "use" not in permissions.get("secrets", []):
            return httpx.Response(403, json={"code": "permission_denied"})
        secret = self.secrets.get(body["secret_id"])
        if secret is None or secret["org_id"] != body["org_id"]:
            return httpx.Response(404, json={"code": "not_found"})
        self.sealed_values.append(seal(secret["value"]))
        return httpx.Response(200, json={"value": self.sealed_values[-1]})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _org(self, request) -> int | None:
        raw = request.headers.get("X-Organization-Id")
        return int(raw) if raw else None

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if request.headers.get("X-Api-Key") is None and not request.headers.get("Authorization", "").startswith("Bearer "):
            return httpx.Response(401, json={"detail": "Authentication credentials were not provided."})
        if method == "POST" and path == "/api/run-session/":
            if self.run_session_response:
                return httpx.Response(*self.run_session_response[:1], json=self.run_session_response[1])
            body = json.loads(request.content)
            if body["graph_id"] not in self.graphs:
                return httpx.Response(404, json={"status_code": 404, "code": "graph_not_found", "message": "Provided graph does not exist"})
            session_id, self.next_session_id = self.next_session_id, self.next_session_id + 1
            self.sessions[session_id] = {"org_id": self.graphs[body["graph_id"]]["org_id"], "status": "run", "token_usage": {}, "body": body}
            if self.lose_run_session_response:
                raise httpx.ReadTimeout("run-session answer lost", request=request)
            return httpx.Response(201, json={"session_id": session_id})
        if match := re.fullmatch(r"/api/sessions/(\d+)/stop/", path):
            session_id = int(match.group(1))
            if session_id not in self.sessions:
                return httpx.Response(404, json={"code": "session_not_found"})
            self.stopped.append(session_id)
            return httpx.Response(204)
        if match := re.fullmatch(r"/api/sessions/(\d+)/", path):
            session = self.sessions.get(int(match.group(1)))
            if session is None or session["org_id"] != self._org(request):
                return httpx.Response(404, json={"code": "session_not_found"})
            return httpx.Response(200, json={"id": int(match.group(1)), "status": session["status"], "token_usage": session["token_usage"]})
        if path == "/api/graph-session-messages/":
            session_id = int(request.url.params["session_id"])
            session = self.sessions.get(session_id)
            if session is None or session["org_id"] != self._org(request):
                return httpx.Response(404, json={"code": "not_found"})
            limit, offset = int(request.url.params.get("limit", 100)), int(request.url.params.get("offset", 0))
            results = self.messages.get(session_id, [])
            more = offset + limit < len(results)
            return httpx.Response(200, json={"count": len(results), "next": "more" if more else None, "previous": None, "results": results[offset : offset + limit]})
        if match := re.fullmatch(r"/api/graphs/(\d+)/", path):
            if request.headers.get("Authorization", "").startswith("Bearer "):
                # Like HasOrgPermission: authentication, then membership and flows:read, before the lookup.
                token = request.headers["Authorization"].removeprefix("Bearer ")
                if not self.users.get(token, {}).get("active"):
                    return httpx.Response(401, json={"detail": "Given token not valid for any token type"})
                answer = self.permissions.get((token, self._org(request)))
                if answer is None or (answer != "*" and "read" not in answer.get("flows", [])):
                    return httpx.Response(403, json={"status_code": 403, "code": "permission_denied", "message": "You do not have permission to read flows."})
                if int(match.group(1)) in self.hidden_graphs.get(token, set()):
                    return httpx.Response(404, json={"code": "not_found"})
            graph = self.graphs.get(int(match.group(1)))
            if graph is None or graph["org_id"] != self._org(request):
                return httpx.Response(404, json={"code": "not_found"})
            return httpx.Response(200, json={
                "id": int(match.group(1)),
                "start_node_list": [{"variables": graph["start_variables"]}] if graph.get("start_variables") is not None else [],
                "end_node_list": [{"output_map": graph["output_map"]}] if graph.get("output_map") is not None else [],
            })
        if method == "POST" and path == "/api/auth/introspect/":
            if self.introspect_status is None:
                raise httpx.ConnectError("EpicStaff is unreachable", request=request)
            if self.introspect_status != 200:
                return httpx.Response(self.introspect_status)
            token = json.loads(request.content)["token"]
            answer = dict(self.users.get(token, {"active": False}))
            if self.introspect_omits_display_name:
                answer.pop("display_name", None)
            elif answer.get("active"):
                # Like EpicStaff: the stored name, else one derived from the email.
                answer.setdefault("display_name", answer["email"].split("@")[0])
            return httpx.Response(200, json=answer)
        if path == "/api/permissions/me/":
            token = request.headers["Authorization"].removeprefix("Bearer ")
            answer = self.permissions.get((token, self._org(request)))
            if answer is None:
                return httpx.Response(403, json={"status_code": 403, "code": "forbidden", "message": "Not a member"})
            return httpx.Response(200, json={"org_id": self._org(request), "is_superadmin": answer == "*", "role": None, "permissions": answer})
        if method == "POST" and path == "/api/internal/user-actions/":
            if request.headers.get("X-Api-Key") is None:
                return httpx.Response(403, json={"detail": "This endpoint requires system API key authentication."})
            if self.user_action_status is None:
                raise httpx.ConnectError("EpicStaff is unreachable", request=request)
            if self.user_action_status != 204:
                return httpx.Response(self.user_action_status)
            self.user_actions.append(json.loads(request.content))
            return httpx.Response(204)
        if method == "POST" and path == SEALED_VALUE_PATH:
            return (self.respond_sealed_value or self._sealed_value)(request)
        return httpx.Response(404, json={"code": "unknown_route", "message": path})
