from functools import partial

from django.conf import settings
from django.contrib.auth import get_user_model
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed, UnsupportedMediaType
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView
from src.shared.models import UserAction
from user_audit.actor import Actor, actor_from_request
from user_audit.background import run_off_request
from user_audit.recorder import record_for_user_orgs
from user_audit.targets import describe_user
from utils.logger import logger

from rbac.access.gates import DenyApiKeyAuth, IsSuperadmin
from rbac.access.principals import user_api_key_org_id
from rbac.exceptions import (
    FirstSetupDisabledError,
    InvalidRefreshTokenError,
)
from rbac.identity.authentication import ApiKeyAuthentication, JwtAuthentication
from rbac.identity.first_setup import FirstSetupService
from rbac.identity.first_setup_mode import FirstSetupMode
from rbac.identity.passwords.failure_description import describe_failure
from rbac.identity.passwords.recovery import PasswordRecoveryService
from rbac.identity.refresh_cookie import (
    clear_refresh_cookie,
    get_refresh_from_cookie,
    read_remember_me_claim,
    set_refresh_cookie,
)
from rbac.identity.reset_user import ResetUserService
from rbac.identity.tickets import sse_ticket_service, ws_ticket_service
from rbac.identity.tokens import TokenPair
from rbac.models import ApiKey, OrganizationUser
from rbac.schemas.auth import (
    API_KEY_VALIDATE_GET,
    FIRST_SETUP_GET,
    FIRST_SETUP_POST,
    LOGIN_POST,
    LOGOUT_POST,
    REFRESH_POST,
    RESET_USER_POST,
    SSE_TICKET_POST,
    SWAGGER_TOKEN_POST,
    TOKEN_INTROSPECT_POST,
    WS_TICKET_POST,
)
from rbac.serializers.auth import (
    AdminPasswordResetSerializer,
    LoginSerializer,
    PasswordBoundTokenRefreshSerializer,
    PasswordResetConfirmResponseSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestResponseSerializer,
    PasswordResetRequestSerializer,
    TokenIntrospectRequestSerializer,
)
from rbac.throttles import (
    LoginAccountThrottle,
    LoginIpThrottle,
    LoginThrottle,
    PasswordResetConfirmThrottle,
    PasswordResetRequestIpThrottle,
    PasswordResetRequestThrottle,
    TokenRefreshThrottle,
)
from rbac.validation.auth import AuthValidationService

JSON_MEDIA_TYPE = "application/json"


def _require_json_body(request) -> None:
    """Refuse a request whose body is not JSON, before the body is read.

    The anonymous views that start a session take JSON only. A cross-site form, or a
    `no-cors` fetch from a plugin page on a sibling host, can send only form, multipart or
    `text/plain` bodies without a CORS preflight; refusing those stops a page from logging the
    browser in to an account of the page's choosing. Checked explicitly because DRF does not
    parse, and so never refuses, an empty body.

    Raises:
        UnsupportedMediaType: The `Content-Type` media type is not `application/json`.
    """
    media_type = (request.content_type or "").split(";", 1)[0].strip().lower()
    if media_type != JSON_MEDIA_TYPE:
        raise UnsupportedMediaType(request.content_type)


def _user_actor(user) -> Actor:
    return Actor(user_id=user.pk, email=user.email, api_key_name=None)


# The longest valid email address; anything longer is cut so one request
# cannot write megabytes into the log.
_LOGGED_ACCOUNT_MAX_LENGTH = 254


def _log_failed_login(request, email) -> None:
    """Record a refused login with the account it named and the caller's address.

    The address is resolved the way the login throttles resolve it, so the log
    line matches the bucket that counts the attempt. `!r` keeps a submitted
    value with line breaks on one log line.

    The account is logged as typed, so a password typed into the email field
    lands in the log. Accepted: naming the targeted account is the point of
    the line, and the log is operator-only.
    """
    account = email[:_LOGGED_ACCOUNT_MAX_LENGTH] if isinstance(email, str) else None
    # Bound above, so exempt from the logger's 200-character cut, which would
    # otherwise drop the address after a long account.
    logger.bind(audit=True).warning(
        "login_failed account={account!r} address={address!r}",
        account=account,
        address=LoginIpThrottle().get_ident(request),
    )


class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer
    throttle_classes = [LoginThrottle, LoginIpThrottle, LoginAccountThrottle]
    throttle_account_field = "email"
    parser_classes = [JSONParser]

    _validator = AuthValidationService()

    @extend_schema(**LOGIN_POST)
    def post(self, request, *args, **kwargs):
        _require_json_body(request)
        # Shape-check both fields and aggregate missing/blank errors
        # before delegating to simplejwt. Wrong-credential errors stay a
        # flat 401 to avoid user-enumeration leaks.
        cleaned = self._validator.validate_login(request.data)
        try:
            response = super().post(request, *args, **kwargs)
        except AuthenticationFailed:
            _log_failed_login(request, request.data.get("email"))
            self._record_sign_in(cleaned["email"], UserAction.SIGN_IN_FAILED)
            raise
        if response.status_code == 200:
            self._record_sign_in(cleaned["email"], UserAction.SIGNED_IN)
            refresh_token = response.data.pop("refresh", None)
            if refresh_token:
                remember_me = bool(request.data.get("remember_me", False))
                set_refresh_cookie(response, refresh_token, remember_me=remember_me)
        return response

    @staticmethod
    def _record_sign_in(login: str, action: str) -> None:
        # Best-effort, and skipped with the switch off: it must never change the login's
        # response.
        if not settings.USER_AUDIT_TRAIL_ENABLED:
            return
        if action == UserAction.SIGN_IN_FAILED:
            # After the 401 is sent: the work below takes time only for an existing account.
            run_off_request(partial(_record_sign_in_for_account, login, action))
        else:
            _record_sign_in_for_account(login, action)


def _record_sign_in_for_account(login: str, action: str) -> None:
    # The login is read only to find the account, the way the serializer's backend does; an
    # unknown login records nothing, and the password is never read. Never raises, on the
    # request thread or off it; a failure is logged only by where it was raised, because
    # its message and locals can hold the login email.
    try:
        user_model = get_user_model()
        user = user_model.objects.filter(**{user_model.USERNAME_FIELD: login}).first()
        if user is not None:
            record_for_user_orgs(action=action, actor=_user_actor(user))
    except Exception as error:
        logger.error(
            "Failed to record user action {} for a login {}", action, describe_failure(error)
        )


class LogoutView(APIView):
    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated]
    uses_organization_context = False

    @extend_schema(**LOGOUT_POST)
    def post(self, request):
        refresh_value = get_refresh_from_cookie(request)
        if refresh_value:
            try:
                token = RefreshToken(refresh_value)
                # Ownership check: a leaked refresh token must not let a
                # third party log the owner out.
                token_user_id = token.payload.get("user_id")
                if token_user_id is None or int(token_user_id) != request.user.id:
                    raise InvalidRefreshTokenError()
                token.blacklist()
            except TokenError as exc:
                raise InvalidRefreshTokenError() from exc
        response = Response(
            {"detail": "Logged out."},
            status=status.HTTP_205_RESET_CONTENT,
        )
        clear_refresh_cookie(response)
        actor = actor_from_request(request)
        if actor is not None:
            record_for_user_orgs(action=UserAction.SIGNED_OUT, actor=actor)
        return response


class SseTicketView(APIView):
    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated]
    uses_organization_context = False

    @extend_schema(**SSE_TICKET_POST)
    def post(self, request):
        if not getattr(request.user, "is_authenticated", False) or not hasattr(
            request.user, "email"
        ):
            return Response(
                {"detail": "This endpoint requires a user context."},
                status=status.HTTP_403_FORBIDDEN,
            )
        ticket, ttl = sse_ticket_service.issue(
            request.user, api_key_org_id=user_api_key_org_id(request)
        )
        return Response({"ticket": ticket, "expires_in": ttl})


class WsTicketView(APIView):
    """
    Issue a single-use WebSocket ticket bound to the calling user.
    The client appends `?ticket=<value>` when opening the WS connection
    because WebSocket connections cannot carry an Authorization header.
    """

    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated]
    uses_organization_context = False

    @extend_schema(**WS_TICKET_POST)
    def post(self, request):
        if not getattr(request.user, "is_authenticated", False) or not hasattr(
            request.user, "email"
        ):
            return Response(
                {"detail": "This endpoint requires a user context."},
                status=status.HTTP_403_FORBIDDEN,
            )
        ticket, ttl = ws_ticket_service.issue(
            request.user, api_key_org_id=user_api_key_org_id(request)
        )
        return Response({"ticket": ticket, "expires_in": ttl})


class FirstSetupView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    parser_classes = [JSONParser]

    _service = FirstSetupService()
    _validator = AuthValidationService()

    @extend_schema(**FIRST_SETUP_GET)
    def get(self, request):
        # `needs_setup` stays false whenever the HTTP path is closed, so the
        # frontend never offers a setup form it cannot submit.
        http_allowed = FirstSetupMode.is_http_allowed(settings.FIRST_SETUP_MODE)
        return Response(
            {
                "needs_setup": http_allowed and self._service.is_setup_required(),
                "setup_mode": settings.FIRST_SETUP_MODE,
            }
        )

    @extend_schema(**FIRST_SETUP_POST)
    def post(self, request):
        _require_json_body(request)
        if not FirstSetupMode.is_http_allowed(settings.FIRST_SETUP_MODE):
            raise FirstSetupDisabledError()

        cleaned = self._validator.validate_first_setup(request.data)

        result = self._service.setup(
            email=cleaned["email"],
            password=cleaned["password"],
            display_name=cleaned["display_name"],
        )
        tokens = TokenPair.for_user(result.user)

        response = Response(
            {
                "user": {
                    "id": result.user.id,
                    "email": result.user.email,
                    "display_name": result.user.display_name,
                    "is_superadmin": result.user.is_superadmin,
                },
                "organization": {
                    "id": result.organization.id,
                    "name": result.organization.name,
                    "is_active": result.organization.is_active,
                },
                "access": tokens.access,
            },
            status=status.HTTP_201_CREATED,
        )
        # First-setup has no remember-me opt-in: default to the 30-min session.
        set_refresh_cookie(response, tokens.refresh, remember_me=False)
        return response


class TokenIntrospectView(APIView):
    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated]
    uses_organization_context = False

    @extend_schema(**TOKEN_INTROSPECT_POST)
    def post(self, request):
        if not isinstance(request.auth, ApiKey) or request.auth.key_type != ApiKey.KeyType.SYSTEM:
            return Response(
                {"detail": "System API key required"},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = TokenIntrospectRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = serializer.validated_data["token"]

        # The same rule as Bearer authentication: signature, expiry, token
        # type, user exists and is active, and the password binding.
        jwt_authentication = JwtAuthentication()
        try:
            access = jwt_authentication.get_validated_token(token)
            user = jwt_authentication.get_user(access)
        except (InvalidToken, AuthenticationFailed, TokenError):
            return Response({"active": False}, status=status.HTTP_200_OK)

        # A deactivated organization grants its members nothing, so realtime,
        # which admits a connection only to a listed org, must not see it.
        org_ids = list(
            OrganizationUser.objects.filter(user_id=user.pk, org__is_active=True).values_list(
                "org_id", flat=True
            )
        )

        return Response(
            {
                "active": True,
                "user_id": user.pk,
                "email": access.get("email"),
                "display_name": user.effective_display_name,
                "scopes": access.get("scopes", []),
                "org_ids": org_ids,
                "is_superadmin": user.is_superadmin,
            },
            status=status.HTTP_200_OK,
        )


class ApiKeyValidateView(APIView):
    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated]
    uses_organization_context = False

    @extend_schema(**API_KEY_VALIDATE_GET)
    def get(self, request):
        key = request.auth
        if not isinstance(key, ApiKey):
            return Response(
                {"detail": "API key required"},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(
            {
                "active": True,
                "name": key.name,
                "prefix": key.prefix,
                "owner_user_id": key.created_by_id,
                "org_id": key.org_id,
            },
            status=status.HTTP_200_OK,
        )


class SwaggerTokenView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [LoginThrottle, LoginIpThrottle, LoginAccountThrottle]
    throttle_account_field = "username"

    @extend_schema(**SWAGGER_TOKEN_POST)
    def post(self, request):
        serializer = LoginSerializer(
            data={
                "email": request.data.get("username"),
                "password": request.data.get("password"),
            }
        )
        try:
            is_valid = serializer.is_valid()
        except AuthenticationFailed:
            _log_failed_login(request, request.data.get("username"))
            raise
        if not is_valid:
            _log_failed_login(request, request.data.get("username"))
            return Response(
                {"error": "Invalid credentials"},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        return Response(
            {
                "access_token": serializer.validated_data["access"],
                "token_type": "bearer",
            }
        )


class PasswordResetRequestView(APIView):
    """Anonymous password-reset initiation.

    Uniform 200 response by design — does not reveal whether the email
    exists. The response also flags whether SMTP is configured; without it
    self-service reset is disabled and `detail` sends the user to an
    administrator, matching the frontend's "reset unavailable" copy.
    """

    _DETAIL_LINK_SENT = "If the email is registered, a reset link has been sent."
    _DETAIL_RESET_UNAVAILABLE = (
        "Password reset by email isn't available on this server. "
        "Ask your administrator to reset your password."
    )

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [PasswordResetRequestThrottle, PasswordResetRequestIpThrottle]

    _validator = AuthValidationService()
    _service = PasswordRecoveryService()

    @extend_schema(
        summary="Request a password reset",
        request=PasswordResetRequestSerializer,
        responses={200: PasswordResetRequestResponseSerializer},
    )
    def post(self, request):
        cleaned = self._validator.validate_password_reset_request(request.data)
        smtp_configured = self._service.request_reset(cleaned["email"])["smtp_configured"]
        return Response(
            {
                "detail": (
                    self._DETAIL_LINK_SENT if smtp_configured else self._DETAIL_RESET_UNAVAILABLE
                ),
                "smtp_configured": smtp_configured,
            },
            status=status.HTTP_200_OK,
        )


class PasswordResetConfirmView(APIView):
    """Consume a reset token and set a new password. Single-use, TTL-bound."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [PasswordResetConfirmThrottle]

    _validator = AuthValidationService()
    _service = PasswordRecoveryService()

    @extend_schema(
        summary="Confirm a password reset",
        request=PasswordResetConfirmSerializer,
        responses={
            200: PasswordResetConfirmResponseSerializer,
            400: OpenApiResponse(description="Token invalid/expired/used or weak password"),
        },
    )
    def post(self, request):
        cleaned = self._validator.validate_password_reset_confirm(request.data)
        user = self._service.confirm_reset(cleaned["token"], cleaned["new_password"])
        record_for_user_orgs(
            action=UserAction.PASSWORD_RESET,
            actor=_user_actor(user),
            target_description=describe_user(user),
        )
        return Response(
            {"detail": "Password has been reset."},
            status=status.HTTP_200_OK,
        )


class AdminPasswordResetView(APIView):
    """Superadmin-only: set any user's password to a value the admin supplies.

    JWT-only: an API key (including the superadmin-equivalent SYSTEM key)
    must not be able to take over an account by setting its password.

    Defense-in-depth: the IsSuperadmin permission class rejects non-superadmin
    callers with the project's standard 403 envelope before the service is
    reached. The in-service `actor.is_superadmin` check inside
    `PasswordRecoveryService.admin_reset` stays as a redundant safety net.
    """

    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated, DenyApiKeyAuth, IsSuperadmin]
    uses_organization_context = False

    _validator = AuthValidationService()
    _service = PasswordRecoveryService()

    @extend_schema(
        summary="Reset another user's password (superadmin)",
        description=(
            "Sets the user's password and revokes their sessions. Their personal "
            "API keys are revoked only when `revoke_api_keys` is `true` "
            "(default `false`)."
        ),
        request=AdminPasswordResetSerializer,
        responses={
            204: OpenApiResponse(description="Password reset"),
            400: OpenApiResponse(description="Weak password, or a non-boolean `revoke_api_keys`"),
            403: OpenApiResponse(description="Superadmin required"),
            404: OpenApiResponse(description="User not found"),
        },
    )
    def post(self, request):
        cleaned = self._validator.validate_admin_password_reset(request.data)
        target = self._service.admin_reset(
            request.user,
            cleaned["user_id"],
            cleaned["new_password"],
            revoke_api_keys=cleaned["revoke_api_keys"],
        )
        record_for_user_orgs(
            action=UserAction.PASSWORD_RESET,
            actor=actor_from_request(request),
            target_description=describe_user(target),
            org_user_id=target.pk,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class CookieTokenRefreshView(APIView):
    """Read the refresh token from the HttpOnly cookie, validate it via
    SimpleJWT, and return a fresh access token.  When token rotation is
    enabled the new refresh token is set as a cookie as well."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [TokenRefreshThrottle]

    @extend_schema(**REFRESH_POST)
    def post(self, request):
        refresh_value = get_refresh_from_cookie(request)
        if not refresh_value:
            return Response(
                {"detail": "No refresh token."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Read persistence intent before rotation so it survives on the new token.
        remember_me = read_remember_me_claim(refresh_value)

        serializer = PasswordBoundTokenRefreshSerializer(data={"refresh": refresh_value})
        try:
            serializer.is_valid(raise_exception=True)
        # AuthenticationFailed: the token's user is deactivated. The cookie is
        # as dead as an expired one, so it is cleared the same way.
        except (TokenError, AuthenticationFailed):
            response = Response(
                {"detail": "Token is invalid or expired."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
            clear_refresh_cookie(response)
            return response

        response = Response({"access": serializer.validated_data["access"]})
        new_refresh = serializer.validated_data.get("refresh")
        if new_refresh:
            set_refresh_cookie(response, new_refresh, remember_me=remember_me)
        return response


class ResetUserView(APIView):
    """Superadmin-only: wipe every user and recreate a single superadmin.

    JWT-only: an API key (including the SYSTEM key) must not be able to
    erase every account on the instance.
    """

    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated, DenyApiKeyAuth, IsSuperadmin]
    uses_organization_context = False

    _service = ResetUserService()
    _validator = AuthValidationService()

    @extend_schema(**RESET_USER_POST)
    def post(self, request):
        cleaned = self._validator.validate_reset_user(request.data)

        user = self._service.reset(
            email=cleaned["email"],
            password=cleaned["password"],
            display_name=cleaned["display_name"],
            actor=request.user,
        )
        tokens = TokenPair.for_user(user)

        response = Response(
            {"access": tokens.access},
            status=status.HTTP_201_CREATED,
        )
        set_refresh_cookie(response, tokens.refresh, remember_me=True)
        return response
