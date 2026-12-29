from django.urls import include, path
from rest_framework.routers import SimpleRouter

from import_export.views.transfer_job_views import TransferJobViewSet

router = SimpleRouter()
router.register(r"transfer-jobs", TransferJobViewSet, basename="transfer-jobs")

urlpatterns = [
    path("", include(router.urls)),
]
