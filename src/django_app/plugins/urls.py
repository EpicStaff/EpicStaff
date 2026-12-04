from django.urls import path

from plugins.gateway.development_spa_check_view import development_spa_check
from plugins.gateway.gateway_check_view import gateway_check
from plugins.gateway.host_proof_view import PluginHostProofView
from plugins.views.activity import (
    OrganizationServiceAccountViewSet,
    PluginActivityViewSet,
    PluginAdminActivityView,
)
from plugins.views.admin_backend import (
    PluginLimitsView,
    PluginRestartView,
    PluginRuntimeView,
    PluginSettingsView,
)
from plugins.views.admin_development import (
    PluginDevelopmentRuntimeFileView,
    PluginDevelopmentView,
)
from plugins.views.admin_grant_lifecycle import (
    PluginGrantResumeView,
    PluginGrantSuspendPreviewView,
    PluginGrantSuspendView,
)
from plugins.views.admin_market_sources import (
    MarketSourceDetailView,
    MarketSourceKeyConfirmView,
    MarketSourceListView,
    MarketSourcePreviewView,
    MarketSourceReadTokenView,
    MarketSourceSyncView,
)
from plugins.views.admin_org_removed_jobs import (
    OrgRemovedJobRetryView,
    OrgRemovedJobSkipView,
    PluginOrgRemovedJobListView,
)
from plugins.views.admin_plugin_lifecycle import (
    PluginGrantDetailView,
    PluginGrantPurgePreviewView,
    PluginPurgePreviewView,
    PluginReinstallView,
    PluginRetryRemovalView,
    PluginUninstallView,
)
from plugins.views.admin_plugin_store import PluginStoreInstallView
from plugins.views.admin_plugins import (
    PluginDetailView,
    PluginGrantListView,
    PluginGrantRetryHookView,
    PluginListView,
    PluginPackageApproveView,
    PluginPackageRejectView,
    PluginPackageReviewView,
    PluginPackageUploadView,
    PluginUploadPermissionView,
)
from plugins.views.admin_role_permissions import PluginRolePermissionViewSet
from plugins.views.admin_upgrades import (
    PluginBackupListView,
    PluginBackupRestoreView,
    PluginUpgradeCancelView,
    PluginUpgradeRetryView,
)
from plugins.views.available_plugins import AvailablePluginsView
from plugins.views.login import PluginAuthorizeView, PluginTokenView
from plugins.views.login_organizations import PluginLoginOrganizationsView
from plugins.views.node_api import (
    DesiredStateView,
    HookJobClaimView,
    HookJobResultView,
    NodePackageView,
    NodeReportView,
    RuntimeCredentialsView,
    UpgradeAdvanceView,
)
from plugins.views.organization_plugins import (
    OrganizationPluginRemovalPreviewView,
    OrganizationPluginRemoveView,
    OrganizationPluginRequestView,
    OrganizationPluginResumeView,
    OrganizationPluginView,
)
from plugins.views.plugin_store import (
    PluginStoreFacetsView,
    PluginStoreListView,
    PluginStoreMediaView,
    PluginStorePluginView,
)
from plugins.views.public_config import (
    PluginIconView,
    PluginJwksView,
    PluginNavigationIconView,
    PluginPublicConfigView,
)
from plugins.views.runtime_api import PeopleLookupView, PluginPersonView, ServiceAccountMeView

role_plugin_rows = PluginRolePermissionViewSet.as_view({"get": "rows"})
role_plugin_permissions = PluginRolePermissionViewSet.as_view({"get": "retrieve", "put": "update"})
plugin_activity_list = PluginActivityViewSet.as_view({"get": "list"})
plugin_activity_detail = PluginActivityViewSet.as_view({"get": "retrieve"})
organization_service_accounts = OrganizationServiceAccountViewSet.as_view({"get": "list"})

urlpatterns = [
    path("api/admin/plugins/", PluginListView.as_view(), name="admin-plugins"),
    path(
        "api/admin/plugins/packages/",
        PluginPackageUploadView.as_view(),
        name="admin-plugin-packages",
    ),
    path(
        "api/admin/plugins/packages/upload-permission/",
        PluginUploadPermissionView.as_view(),
        name="admin-plugin-package-upload-permission",
    ),
    path(
        "api/admin/plugins/packages/<int:package_id>/review/",
        PluginPackageReviewView.as_view(),
        name="admin-plugin-package-review",
    ),
    path(
        "api/admin/plugins/packages/<int:package_id>/approve/",
        PluginPackageApproveView.as_view(),
        name="admin-plugin-package-approve",
    ),
    path(
        "api/admin/plugins/packages/<int:package_id>/reject/",
        PluginPackageRejectView.as_view(),
        name="admin-plugin-package-reject",
    ),
    path(
        "api/admin/plugins/<str:identifier>/",
        PluginDetailView.as_view(),
        name="admin-plugin-detail",
    ),
    path(
        "api/admin/plugins/<str:identifier>/grants/",
        PluginGrantListView.as_view(),
        name="admin-plugin-grants",
    ),
    path(
        "api/admin/plugins/<str:identifier>/uninstall/",
        PluginUninstallView.as_view(),
        name="admin-plugin-uninstall",
    ),
    path(
        "api/admin/plugins/<str:identifier>/reinstall/",
        PluginReinstallView.as_view(),
        name="admin-plugin-reinstall",
    ),
    path(
        "api/admin/plugins/<str:identifier>/purge-preview/",
        PluginPurgePreviewView.as_view(),
        name="admin-plugin-purge-preview",
    ),
    path(
        "api/admin/plugins/<str:identifier>/retry-removal/",
        PluginRetryRemovalView.as_view(),
        name="admin-plugin-retry-removal",
    ),
    path(
        "api/admin/plugins/<str:identifier>/upgrade/cancel/",
        PluginUpgradeCancelView.as_view(),
        name="admin-plugin-upgrade-cancel",
    ),
    path(
        "api/admin/plugins/<str:identifier>/upgrade/retry/",
        PluginUpgradeRetryView.as_view(),
        name="admin-plugin-upgrade-retry",
    ),
    path(
        "api/admin/plugins/<str:identifier>/backups/",
        PluginBackupListView.as_view(),
        name="admin-plugin-backups",
    ),
    path(
        "api/admin/plugins/<str:identifier>/backups/<int:backup_id>/restore/",
        PluginBackupRestoreView.as_view(),
        name="admin-plugin-backup-restore",
    ),
    path(
        "api/admin/plugins/<str:identifier>/grants/<int:grant_id>/",
        PluginGrantDetailView.as_view(),
        name="admin-plugin-grant-detail",
    ),
    path(
        "api/admin/plugins/<str:identifier>/grants/<int:grant_id>/purge-preview/",
        PluginGrantPurgePreviewView.as_view(),
        name="admin-plugin-grant-purge-preview",
    ),
    path(
        "api/admin/plugins/<str:identifier>/org-removed-jobs/",
        PluginOrgRemovedJobListView.as_view(),
        name="admin-plugin-org-removed-jobs",
    ),
    path(
        "api/admin/plugins/<str:identifier>/org-removed-jobs/<int:job_id>/retry/",
        OrgRemovedJobRetryView.as_view(),
        name="admin-plugin-org-removed-job-retry",
    ),
    path(
        "api/admin/plugins/<str:identifier>/org-removed-jobs/<int:job_id>/skip/",
        OrgRemovedJobSkipView.as_view(),
        name="admin-plugin-org-removed-job-skip",
    ),
    path(
        "api/admin/plugins/<str:identifier>/grants/<int:grant_id>/retry-hook/",
        PluginGrantRetryHookView.as_view(),
        name="admin-plugin-grant-retry-hook",
    ),
    path(
        "api/admin/plugins/<str:identifier>/grants/<int:grant_id>/suspend-preview/",
        PluginGrantSuspendPreviewView.as_view(),
        name="admin-plugin-grant-suspend-preview",
    ),
    path(
        "api/admin/plugins/<str:identifier>/grants/<int:grant_id>/suspend/",
        PluginGrantSuspendView.as_view(),
        name="admin-plugin-grant-suspend",
    ),
    path(
        "api/admin/plugins/<str:identifier>/grants/<int:grant_id>/resume/",
        PluginGrantResumeView.as_view(),
        name="admin-plugin-grant-resume",
    ),
    path(
        "api/admin/plugins/<str:identifier>/activity/",
        PluginAdminActivityView.as_view(),
        name="admin-plugin-activity",
    ),
    path(
        "api/admin/plugins/<str:identifier>/settings/",
        PluginSettingsView.as_view(),
        name="admin-plugin-settings",
    ),
    path(
        "api/admin/plugins/<str:identifier>/limits/",
        PluginLimitsView.as_view(),
        name="admin-plugin-limits",
    ),
    path(
        "api/admin/plugins/<str:identifier>/runtime/",
        PluginRuntimeView.as_view(),
        name="admin-plugin-runtime",
    ),
    path(
        "api/admin/plugins/<str:identifier>/restart/",
        PluginRestartView.as_view(),
        name="admin-plugin-restart",
    ),
    path(
        "api/admin/plugins/<str:identifier>/development/",
        PluginDevelopmentView.as_view(),
        name="admin-plugin-development",
    ),
    path(
        "api/admin/plugins/<str:identifier>/development/runtime-file/",
        PluginDevelopmentRuntimeFileView.as_view(),
        name="admin-plugin-development-runtime-file",
    ),
    path(
        "api/admin/plugin-role-permissions/rows/",
        role_plugin_rows,
        name="admin-plugin-role-permission-rows",
    ),
    path(
        "api/admin/plugin-role-permissions/<int:role_id>/",
        role_plugin_permissions,
        name="admin-plugin-role-permissions",
    ),
    path(
        "api/admin/plugin-market-sources/",
        MarketSourceListView.as_view(),
        name="admin-plugin-market-sources",
    ),
    path(
        "api/admin/plugin-market-sources/preview/",
        MarketSourcePreviewView.as_view(),
        name="admin-plugin-market-source-preview",
    ),
    path(
        "api/admin/plugin-market-sources/<int:source_id>/",
        MarketSourceDetailView.as_view(),
        name="admin-plugin-market-source-detail",
    ),
    path(
        "api/admin/plugin-market-sources/<int:source_id>/sync/",
        MarketSourceSyncView.as_view(),
        name="admin-plugin-market-source-sync",
    ),
    path(
        "api/admin/plugin-market-sources/<int:source_id>/keys/confirm/",
        MarketSourceKeyConfirmView.as_view(),
        name="admin-plugin-market-source-key-confirm",
    ),
    path(
        "api/admin/plugin-market-sources/<int:source_id>/read-token/",
        MarketSourceReadTokenView.as_view(),
        name="admin-plugin-market-source-read-token",
    ),
    path(
        "api/admin/plugin-store/install/",
        PluginStoreInstallView.as_view(),
        name="admin-plugin-store-install",
    ),
    path("api/plugin-store/", PluginStoreListView.as_view(), name="plugin-store"),
    path("api/plugin-store/facets/", PluginStoreFacetsView.as_view(), name="plugin-store-facets"),
    path(
        "api/plugin-store/media/<str:sha256>/",
        PluginStoreMediaView.as_view(),
        name="plugin-store-media",
    ),
    path(
        "api/plugin-store/<int:source_id>/<str:plugin_identifier>/",
        PluginStorePluginView.as_view(),
        name="plugin-store-plugin",
    ),
    path("api/plugins/available/", AvailablePluginsView.as_view(), name="plugins-available"),
    path("api/plugins/activity/", plugin_activity_list, name="plugin-activity-list"),
    path(
        "api/plugins/activity/<int:event_id>/",
        plugin_activity_detail,
        name="plugin-activity-detail",
    ),
    path(
        "api/plugins/service-accounts/",
        organization_service_accounts,
        name="plugin-service-accounts",
    ),
    path(
        "api/plugins/<str:identifier>/organization/",
        OrganizationPluginView.as_view(),
        name="plugin-organization",
    ),
    path(
        "api/plugins/<str:identifier>/organization/resume/",
        OrganizationPluginResumeView.as_view(),
        name="plugin-organization-resume",
    ),
    path(
        "api/plugins/<str:identifier>/organization/removal-preview/",
        OrganizationPluginRemovalPreviewView.as_view(),
        name="plugin-organization-removal-preview",
    ),
    path(
        "api/plugins/<str:identifier>/organization/remove/",
        OrganizationPluginRemoveView.as_view(),
        name="plugin-organization-remove",
    ),
    path(
        "api/plugins/<str:identifier>/organization/requests/",
        OrganizationPluginRequestView.as_view(),
        name="plugin-organization-requests",
    ),
    path(
        "api/plugins/<str:identifier>/login-organizations/",
        PluginLoginOrganizationsView.as_view(),
        name="plugin-login-organizations",
    ),
    path("api/auth/plugin-authorize/", PluginAuthorizeView.as_view(), name="plugin-authorize"),
    path("api/auth/plugin-token/", PluginTokenView.as_view(), name="plugin-token"),
    path("api/plugin-public/jwks/", PluginJwksView.as_view(), name="plugin-public-jwks"),
    path(
        "api/plugin-public/<str:identifier>/config/",
        PluginPublicConfigView.as_view(),
        name="plugin-public-config",
    ),
    path(
        "api/plugin-public/<str:identifier>/icon/",
        PluginIconView.as_view(),
        name="plugin-public-icon",
    ),
    path(
        "api/plugin-public/<str:identifier>/icons/<str:file_name>/",
        PluginNavigationIconView.as_view(),
        name="plugin-public-navigation-icon",
    ),
    path("api/plugin-gateway/check/", gateway_check, name="plugin-gateway-check"),
    path(
        "api/plugin-gateway/instance/",
        PluginHostProofView.as_view(),
        name="plugin-gateway-instance",
    ),
    path(
        "api/plugin-gateway/development-spa/",
        development_spa_check,
        name="plugin-gateway-development-spa",
    ),
    path(
        "api/plugin-nodes/self/desired-state/",
        DesiredStateView.as_view(),
        name="plugin-node-desired-state",
    ),
    path(
        "api/plugin-nodes/self/packages/<int:package_id>/",
        NodePackageView.as_view(),
        name="plugin-node-package",
    ),
    path(
        "api/plugin-nodes/self/placements/<int:placement_id>/runtime-credentials/",
        RuntimeCredentialsView.as_view(),
        name="plugin-node-runtime-credentials",
    ),
    path("api/plugin-nodes/self/reports/", NodeReportView.as_view(), name="plugin-node-reports"),
    path(
        "api/plugin-nodes/self/hook-jobs/<int:job_id>/claim/",
        HookJobClaimView.as_view(),
        name="plugin-node-hook-job-claim",
    ),
    path(
        "api/plugin-nodes/self/hook-jobs/<int:job_id>/result/",
        HookJobResultView.as_view(),
        name="plugin-node-hook-job-result",
    ),
    path(
        "api/plugin-nodes/self/upgrades/<int:upgrade_id>/advance/",
        UpgradeAdvanceView.as_view(),
        name="plugin-node-upgrade-advance",
    ),
    path("api/plugin-runtime/me/", ServiceAccountMeView.as_view(), name="plugin-runtime-me"),
    path(
        "api/plugin-runtime/people/lookup/",
        PeopleLookupView.as_view(),
        name="plugin-runtime-people-lookup",
    ),
    path(
        "api/plugin-runtime/people/<int:user_id>/",
        PluginPersonView.as_view(),
        name="plugin-runtime-person",
    ),
]
