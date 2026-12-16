import os

# litellm reads this once, at import: without it every test run fetches the live model
# map from GitHub, and tests asserting real model capabilities change with upstream.
# The Docker images set it too (Dockerfile.dj). Set here because pytest-django imports
# the settings before any conftest or test module can import litellm.
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"

from django_app.settings import *  # noqa: E402

# The suite creates and drops its own database, which needs CREATEDB: the crewdb superuser
# has it, django_app's own role (DJANGO_DB_USER) does not.
DATABASES = {
    **DATABASES,
    "default": {
        **DATABASES["default"],
        "USER": env.str("DB_USER"),
        "PASSWORD": env.str("DB_PASSWORD"),
    },
}

REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    # Real JWT/API-key authentication so `auth_client` (Authorization: Bearer
    # <jwt>) actually resolves `request.user` on viewsets that don't declare
    # their own `authentication_classes` (most ModelViewSets in
    # model_view_sets.py). Leaving this at [] silently turns every such
    # request anonymous, so any org-scoped RBAC assertion (HasOrgPermission,
    # IsAuthenticated) built on top of `auth_client` false-403s regardless of
    # the actual permission logic under test.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rbac.identity.authentication.JwtOrApiKeyAuthentication",
        "plugins.identity.service_account_authentication.PluginServiceAccountAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [],
}

# Avatars go to local disk under MEDIA_ROOT, never to the bucket; the URLs are the
# unsigned `/media/<name>` (AvatarStorage's signing is covered by
# storage_tests/test_avatar_storage.py). Set here, not with override_settings: the
# avatar field resolves its storage once, when models load.
STORAGES = {
    **STORAGES,
    "avatars": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
}

# The existing first-setup API tests exercise the browser flow, so the test
# suite runs in `open` mode. Tests for the gate itself opt in explicitly with
# @override_settings(FIRST_SETUP_MODE="cli_only").
FIRST_SETUP_MODE = FirstSetupMode.OPEN

# Pinned off so the suite does not depend on src/.env: a test that runs on-commit callbacks
# would otherwise start a real sender. Tests of the trail turn it on with the `settings` fixture.
USER_AUDIT_TRAIL_ENABLED = False
SESSION_AUDIT_TRAIL_ENABLED = False

# Pinned off for the same reason: an organization delete that runs its on-commit callbacks
# would otherwise call a real chat service and purge its data for the test organization's id.
# Tests of that purge turn it on with the `settings` fixture and a fake chat.
CHAT_ENABLED = False

# Pinned on so the suite does not depend on src/.env: the voice routes are mounted when the
# URLconf is first imported, and the voice tests expect them. Tests of the flag switched off
# use `realtime_switched` (tests/realtime_flag.py) or `override_settings`.
REALTIME_ENABLED = True
