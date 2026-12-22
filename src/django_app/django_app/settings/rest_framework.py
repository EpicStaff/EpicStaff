from django_app.settings import env

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "django_app.spectacular_schema.OrganizationContextAutoSchema",
    "DEFAULT_PAGINATION_CLASS": "utils.pagination.DefaultLimitOffsetPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
    ],
    "EXCEPTION_HANDLER": "utils.exception_handler.custom_exception_handler",
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rbac.identity.authentication.JwtAuthentication",
        "rbac.identity.authentication.ApiKeyAuthentication",
        # Answers only `Authorization: PluginKey …`, and only while plugins are on.
        "plugins.identity.service_account_authentication.PluginServiceAccountAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    # A view that sets `throttle_classes` must list these too, or it drops them.
    "DEFAULT_THROTTLE_CLASSES": [
        "plugins.throttles.PluginServiceAccountRateThrottle",
    ],
    "NUM_PROXIES": env.int("DJANGO_NUM_PROXIES"),
    "DEFAULT_THROTTLE_RATES": {
        "login": env.str("DJANGO_LOGIN_THROTTLE_RATE"),
        "login_ip": env.str("DJANGO_LOGIN_IP_THROTTLE_RATE"),
        "login_account": env.str("DJANGO_LOGIN_ACCOUNT_THROTTLE_RATE"),
        "password_reset_request": env.str("DJANGO_PASSWORD_RESET_REQUEST_THROTTLE_RATE"),
        "password_reset_request_ip": env.str("DJANGO_PASSWORD_RESET_REQUEST_IP_THROTTLE_RATE"),
        "password_reset_confirm": env.str("DJANGO_PASSWORD_RESET_CONFIRM_THROTTLE_RATE"),
        "token_refresh": env.str("DJANGO_TOKEN_REFRESH_THROTTLE_RATE"),
        "notify_email": env.str("DJANGO_NOTIFY_EMAIL_THROTTLE_RATE"),
        "transfer_job_create": env.str("DJANGO_TRANSFER_JOB_CREATE_THROTTLE_RATE"),
        "run_python_code": env.str("DJANGO_RUN_PYTHON_CODE_THROTTLE_RATE"),
    },
}
