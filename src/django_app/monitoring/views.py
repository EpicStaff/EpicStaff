from django.http import HttpResponse, JsonResponse
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest


async def metrics_view(request) -> HttpResponse:
    return HttpResponse(generate_latest(REGISTRY), content_type=CONTENT_TYPE_LATEST)


async def health_view(request) -> JsonResponse:
    """Answer while this process serves requests; it checks no database, Redis or service."""
    return JsonResponse({"status": "ok"})
