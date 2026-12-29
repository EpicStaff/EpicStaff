from django.conf import settings
from django.urls import path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
)
from rbac.views.auth import SwaggerTokenView
from tables.views.sse_views import ApprovalRequestsSSEViewSwagger, RunSessionSSEViewSwagger

# The API docs, the token endpoint only their "Authorize" button uses, and the
# stubs that document the event streams are served in DEBUG only;
# production exposes none of them.
api_docs_urlpatterns = [
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "swagger/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
    path(
        "rapidoc/",
        SpectacularSwaggerView.as_view(
            url_name="schema", template_name="drf_spectacular/rapidoc.html"
        ),
        name="rapidoc-ui",
    ),
    path("api/auth/swagger-token/", SwaggerTokenView.as_view(), name="swagger_token"),
    path(
        "api/run-session/subscribe/<int:session_id>/swagger/",
        RunSessionSSEViewSwagger.as_view(),
        name="run-session-subscribe-swagger",
    ),
    path(
        "api/approval-requests/subscribe/<int:org_id>/swagger/",
        ApprovalRequestsSSEViewSwagger.as_view(),
        name="approval-requests-subscribe-swagger",
    ),
]

urlpatterns = api_docs_urlpatterns if settings.DEBUG else []
