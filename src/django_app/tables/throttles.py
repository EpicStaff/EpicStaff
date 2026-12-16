from rbac.access.principals import is_pinned_org_principal
from utils.throttling import FixedWindowRateThrottle


class _CallerKeyedThrottle(FixedWindowRateThrottle):
    """
    Keys the bucket on the caller's user id, so a personal API key shares its
    owner's bucket. A pinned principal has no user id; it is keyed on its own
    `rate_limit_key`. An unauthenticated request falls back to the client address.
    """

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if is_pinned_org_principal(user):
            ident = user.rate_limit_key
        elif getattr(user, "pk", None) is not None and user.is_authenticated:
            ident = str(user.pk)
        else:
            ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class NotifyEmailThrottle(_CallerKeyedThrottle):
    """
    Throttle for POST /api/notify/email/ (NotifyEmailView, driven by
    notification_tool / channel='email').

    Unlike LoginThrottle/PasswordResetRequestThrottle -- which serve
    anonymous flows and key on `<ip>|<email>` -- this endpoint requires auth,
    so keying on the caller caps how many emails a single account (human or a
    leaked/prompt-injected API key) can send regardless of which IP the
    request comes from. That is the relevant abuse vector here: an
    authenticated agent using this endpoint as a mail relay to spam arbitrary
    external addresses. Rate is driven by the `notify_email` scope (default
    10/hour, env var `DJANGO_NOTIFY_EMAIL_THROTTLE_RATE`).

    The view refuses plugin credentials before throttling, so the pinned
    principal key only keeps the bucket well-defined.
    """

    scope = "notify_email"


class TransferJobCreateThrottle(_CallerKeyedThrottle):
    """
    Throttle for starting transfer jobs, one bucket for all of them: every export
    job (each `POST .../export-jobs/` and `POST /api/graphs/{id}/partial-export-jobs/`)
    and import uploads (`POST /api/graphs/import-jobs/`,
    `POST /api/source-collections/import-jobs/`, `POST /api/agent-definitions/import-jobs/`).

    The unfinished-job limit caps how many jobs run at once; this caps how
    fast one caller can start them, since a job that fails fast frees its slot
    at once. Keyed on the caller's user id, so a personal API key shares its
    owner's bucket. Rate is driven by the `transfer_job_create` scope (env var
    `DJANGO_TRANSFER_JOB_CREATE_THROTTLE_RATE`).

    A pinned principal has no user id; it is keyed on its own
    `rate_limit_key`. The view refuses it after throttling, so this only keeps
    the key well-defined.
    """

    scope = "transfer_job_create"


class RunPythonCodeThrottle(_CallerKeyedThrottle):
    """
    Throttle for starting Python code test runs: `POST /api/run-python-code/`,
    one bucket for both request forms (`python_code_id` and `target`).

    sandbox_new caps how much code runs at once and how many runs it accepts;
    this caps how fast one caller can start them, so a single member cannot keep
    the shared sandbox full on their own. Keyed on the caller's user id, so a
    personal API key shares its owner's bucket. Rate is driven by the
    `run_python_code` scope (env var `DJANGO_RUN_PYTHON_CODE_THROTTLE_RATE`).

    A plugin service account may start runs too; it has no user id, so it gets
    its own bucket keyed on its `rate_limit_key`, on top of the default
    per-plugin request rate.
    """

    scope = "run_python_code"
