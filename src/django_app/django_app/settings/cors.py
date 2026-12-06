from corsheaders.defaults import default_headers

from django_app.settings import env

CORS_ALLOW_CREDENTIALS = True

CORS_ALLOWED_ORIGINS = env.list("DJANGO_CORS_ALLOWED_ORIGINS")

CORS_ALLOW_HEADERS = (
    *default_headers,
    "dnt",
    "origin",
    "accept-encoding",
    "x-twilio-account-sid",
    "x-twilio-auth-token",
    "x-organization-id",
)

# Response headers a cross-origin frontend may read (not CORS-safelisted).
CORS_EXPOSE_HEADERS = ["X-Download-Manifest"]
