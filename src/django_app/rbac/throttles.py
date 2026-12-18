from rest_framework.throttling import AnonRateThrottle
from utils.throttling import FixedWindowRateThrottle, clear_window_counts


def normalize_login_account(raw) -> str:
    """Return the account an email names as the login throttles count it, "" for a non-string."""
    return raw.lower().strip() if isinstance(raw, str) else ""


def _submitted_account(request, view) -> str:
    """Return the account a login request names, normalized, or "" for none.

    Read from the body field named by the view's `throttle_account_field`:
    the field whose password the view checks. Any other field would let a
    caller name the target in one field and rotate the counted value in
    another.
    """
    account_field = getattr(view, "throttle_account_field", None)
    raw = request.data.get(account_field) if account_field else None
    return normalize_login_account(raw)


class LoginThrottle(FixedWindowRateThrottle):
    """
    Throttle for credential-accepting endpoints (LoginView, SwaggerTokenView,
    PasswordChangeRequestView).

    Bucket key is the composite `<ip>|<email>`, so one account can't be
    guessed at from one IP past the configured rate, and a user locked out by
    their own typos doesn't lock out everyone else behind the same NAT. Rate
    is driven by the `login` scope (default 5/min, env var
    `DJANGO_LOGIN_THROTTLE_RATE`).

    It does not limit an IP that rotates emails (password spraying): every new
    email is a fresh bucket. `LoginIpThrottle` covers that, and both login
    views apply both.

    The email comes from `_submitted_account`. A view without
    `throttle_account_field` (`PasswordChangeRequestView`, whose account is
    the caller) is keyed on the IP alone, whatever the body holds.
    """

    scope = "login"

    def get_cache_key(self, request, view):
        email = _submitted_account(request, view)
        ip = self.get_ident(request)
        ident = f"{ip}|{email}" if email else ip
        return self.cache_format % {"scope": self.scope, "ident": ident}


class LoginIpThrottle(FixedWindowRateThrottle, AnonRateThrottle):
    """
    IP-only throttle for LoginView and SwaggerTokenView, applied alongside
    `LoginThrottle`.

    `LoginThrottle` keys on `<ip>|<email>`, so an IP trying one common
    password against many accounts gets a fresh allowance per account and is
    never stopped; there is no account lockout behind it either. Keyed on IP
    alone, this caps the total number of guesses one address can make,
    whatever emails it names. Its 429 depends only on the caller's IP, so it
    says nothing about which accounts exist. Neither view authenticates
    (`SwaggerTokenView` sets `authentication_classes = []`, `LoginView`
    inherits `()` from simplejwt's `TokenViewBase`), so every caller is
    anonymous and `AnonRateThrottle` always applies.

    Rate is driven by the `login_ip` scope (default 20/min, env var
    `DJANGO_LOGIN_IP_THROTTLE_RATE`). A person logs in a few times a day,
    since the refresh cookie keeps the session alive, so 20/min leaves an
    office behind one NAT room for a morning burst of logins and the odd
    mistyped password, while a single IP is held to four accounts' worth of
    the `ip|email` budget per minute instead of an unbounded number. It also
    bounds the password-hashing work one IP can make the server do.
    """

    scope = "login_ip"


class LoginAccountThrottle(FixedWindowRateThrottle):
    """
    Per-account throttle for LoginView and SwaggerTokenView, applied alongside
    `LoginThrottle` and `LoginIpThrottle`.

    Both of those include the caller's IP, so many addresses together could
    guess one account's password without limit. Keyed on the email alone, this
    caps the guesses against one account from everywhere. The email is counted
    as submitted, registered or not, so its 429 says nothing about which
    accounts exist. A request naming no account is left to the other two.

    Trade-off: anyone can use the bucket up and keep that account from logging
    in until the window passes, and a password reset does not lift it. Hence a
    budget per hour (`login_account` scope, default 30/hour, env var
    `DJANGO_LOGIN_ACCOUNT_THROTTLE_RATE`) that ends on its own, rather than a
    lockout that needs an administrator. An operator can lift it early with
    `manage.py unlock_login <email>`; a caller who keeps sending requests
    fills it again.
    """

    scope = "login_account"

    def get_cache_key(self, request, view):
        email = _submitted_account(request, view)
        if not email:
            return None
        return self._cache_key_for(email)

    @classmethod
    def clear_for_account(cls, email: str) -> str:
        """Empty the account's bucket, so it can log in again before the window ends.

        `email` is normalized here, as a login request's is; callers pass it as typed. Returns
        the normalized email whose bucket was cleared. Raises `ValueError` when the email is
        empty after normalizing. Clearing an email with no bucket is a no-op. The
        `<ip>|<email>` and `<ip>` buckets are left alone: by default they last a minute, and
        they are not keyed by the account alone.
        """
        normalized_email = normalize_login_account(email)
        if not normalized_email:
            raise ValueError("The email is empty.")
        throttle = cls()
        clear_window_counts(
            throttle.cache,
            throttle._cache_key_for(normalized_email),
            throttle.duration,
            throttle.timer(),
        )
        return normalized_email

    def _cache_key_for(self, email: str) -> str:
        return self.cache_format % {"scope": self.scope, "ident": email}


class PasswordResetRequestThrottle(FixedWindowRateThrottle):
    """
    Throttle for POST /api/auth/password-reset/request/.

    Bucket key is `<ip>|<email-lowercased>`, so one mailbox cannot be
    flooded with reset emails from one IP. Rate is driven by the
    `password_reset_request` scope (default 5/hour, env var
    `DJANGO_PASSWORD_RESET_REQUEST_THROTTLE_RATE`).

    It does not limit an IP that rotates emails: every new email is a fresh
    bucket. `PasswordResetRequestIpThrottle` covers that, and the view
    applies both.
    """

    scope = "password_reset_request"

    def get_cache_key(self, request, view):
        raw = request.data.get("email") or ""
        email = raw.lower().strip() if isinstance(raw, str) else ""
        ip = self.get_ident(request)
        ident = f"{ip}|{email}" if email else ip
        return self.cache_format % {"scope": self.scope, "ident": ident}


class PasswordResetRequestIpThrottle(FixedWindowRateThrottle, AnonRateThrottle):
    """
    IP-only throttle for POST /api/auth/password-reset/request/, applied
    alongside `PasswordResetRequestThrottle`.

    Each request queues a background job, and a handful of worker threads
    per process drain them far slower than the endpoint accepts requests.
    An IP rotating random emails would never hit the `ip|email` bucket, but
    would keep the job backlog full, and every legitimate reset would then be
    dropped behind the same "link has been sent" answer. Keyed on IP alone,
    like `PasswordResetConfirmThrottle`; its 429 depends only on the caller's
    IP, so it says nothing about which accounts exist.

    Rate is driven by the `password_reset_request_ip` scope (default 20/hour,
    env var `DJANGO_PASSWORD_RESET_REQUEST_IP_THROTTLE_RATE`). A person needs one or
    two requests; 20 leaves room for several users behind one NAT, while one
    IP can no longer queue jobs faster than two workers clear them.
    """

    scope = "password_reset_request_ip"


class TokenRefreshThrottle(FixedWindowRateThrottle, AnonRateThrottle):
    """
    Throttle for POST /api/auth/refresh/.

    Keyed on IP alone. Unlike the throttles above there is nothing to compose
    the IP with: the refresh token arrives in an HttpOnly cookie, so the
    request carries no caller-supplied identifier at all. `AnonRateThrottle`
    already keys on `get_ident(request)`, so no custom `get_cache_key` is
    needed -- and because the view sets `authentication_classes = []`, every
    caller is anonymous and the throttle always applies.

    Rate is driven by the `token_refresh` scope (default 30/min, env var
    `DJANGO_TOKEN_REFRESH_THROTTLE_RATE`). Deliberately generous: a browser refreshes
    about once per `ACCESS_TOKEN_LIFETIME` (15 min by default), so this only
    bites on automated replay of a stolen or guessed refresh cookie.
    """

    scope = "token_refresh"


class PasswordResetConfirmThrottle(FixedWindowRateThrottle, AnonRateThrottle):
    """
    Throttle for POST /api/auth/password-reset/confirm/.

    Keyed on IP alone, and deliberately NOT on the submitted token: the token
    is the very thing an attacker varies, so keying on it would hand out a
    fresh bucket per guess and throttle nothing. IP is the only stable
    dimension on this request.

    Rate is driven by the `password_reset_confirm` scope (default 10/hour, env
    var `DJANGO_PASSWORD_RESET_CONFIRM_THROTTLE_RATE`). Tight because a legitimate
    user confirms once per reset email, while the endpoint is anonymous and
    each call is a guess at a live token.
    """

    scope = "password_reset_confirm"
