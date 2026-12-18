import { inject } from '@angular/core';
import { Router, Routes } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { authGuard } from './core/guards/auth.guard';
import { bootstrapGuard } from './core/guards/bootstrap.guard';
import { guestGuard } from './core/guards/guest.guard';
import { realtimeEnabledGuard } from './core/guards/realtime-enabled.guard';
import { onboardingGuard, resourceGuard, unassignedGuard } from './core/guards/resource.guard';
import {
    pluginActivityPermissionGuard,
    secretsPermissionGuard,
    settingsGuard,
    settingsIndexGuard,
} from './core/guards/settings.guard';
import { UnsavedChangesGuard } from './core/guards/unsaved-changes.guard';
import {
    permissionGuard,
    superAdminGuard,
    workspaceGuard,
    workspaceIndexGuard,
    workspacePermissionGuard,
} from './core/guards/workspace.guard';
import { HIDE_SIDENAV_ON_PHONE } from './core/services/app-navigation-drawer.service';
import { chatEnabledGuard } from './features/chat/guards/chat-enabled.guard';
import { FILES_TAB } from './features/files/constants/files-tabs';
import { storageTabGuard } from './features/files/guards/storage-tab.guard';
import { availablePluginGuard } from './features/plugins/guards/available-plugin.guard';
import { pluginsEnabledGuard } from './features/plugins/guards/plugins-enabled.guard';
import { pluginPageMatcher } from './features/plugins/pages/plugin-host-page/plugin-page.matcher';
import { CustomToolsPort } from './features/tools/pages/tools-list-page/components/tools-list/custom-tools.port';
import { McpToolsPort } from './features/tools/pages/tools-list-page/components/tools-list/mcp-tools.port';
import { TOOLS_LIST_PORT } from './features/tools/pages/tools-list-page/components/tools-list/tools-list-port';
import { MainLayoutComponent } from './layouts/main-layout/main-layout.component';
import { RoutedAuthShellComponent } from './layouts/routed-auth-shell/routed-auth-shell.component';
import { PermissionsService } from './services/auth/permissions.service';
import { LastVisitedTabService } from './services/last-visited-tab.service';
import { executionTimeoutLimitsResolver } from './visual-programming/services/execution-timeout-limits.resolver';

export const routes: Routes = [
    {
        path: 'login',
        loadComponent: () =>
            import('./features/auth/components/login-page/login-page.component').then((m) => m.LoginPageComponent),
        canActivate: [guestGuard],
    },
    {
        path: 'sign-up',
        loadComponent: () =>
            import('./features/auth/components/sign-up-page/sign-up-page.component').then((m) => m.SignUpPageComponent),
        canActivate: [guestGuard],
    },
    {
        path: 'forgot-password',
        loadComponent: () =>
            import('./features/auth/components/forgot-pass-page/forgot-password-page.component').then(
                (m) => m.ForgotPasswordPageComponent
            ),
        canActivate: [guestGuard],
    },
    {
        path: 'reset-password',
        loadComponent: () =>
            import('./features/auth/components/reset-password-page/reset-password-page.component').then(
                (m) => m.ResetPasswordPageComponent
            ),
        canActivate: [guestGuard],
    },
    {
        // A plugin page's sign-in, often inside the plugin's frame. No guestGuard: a person who is already signed in
        // continues the sign-in at once instead of being sent into EpicStaff.
        path: 'plugin-login',
        loadComponent: () =>
            import('./features/plugins/pages/plugin-login-continue-page/plugin-login-continue-page.component').then(
                (m) => m.PluginLoginContinuePageComponent
            ),
    },
    {
        path: '',
        component: RoutedAuthShellComponent,
        canActivate: [authGuard, bootstrapGuard],
        children: [
            {
                path: 'onboarding',
                loadComponent: () =>
                    import('./features/auth/components/onboarding-page/onboarding-page.component').then(
                        (m) => m.OnboardingPageComponent
                    ),
                canActivate: [onboardingGuard],
            },
            {
                path: 'unassigned',
                loadComponent: () =>
                    import('./features/auth/components/unassigned-user-page/unassigned-user-page.component').then(
                        (m) => m.UnassignedUserPageComponent
                    ),
                canActivate: [unassignedGuard],
            },
            {
                // Which organization a plugin page signs in to; signed in, without EpicStaff's layout, often inside
                // the plugin's frame.
                path: 'plugin-choose-org',
                loadComponent: () =>
                    import('./features/plugins/pages/plugin-org-chooser-page/plugin-org-chooser-page.component').then(
                        (m) => m.PluginOrgChooserPageComponent
                    ),
                canActivate: [pluginsEnabledGuard],
            },
            {
                path: '',
                component: MainLayoutComponent,
                canActivate: [resourceGuard],
                children: [
                    {
                        path: '',
                        canActivate: [
                            () => {
                                return inject(Router).parseUrl(inject(PermissionsService).resolveDefaultRoute());
                            },
                        ],
                        children: [],
                    },
                    {
                        path: 'agents',
                        loadComponent: () =>
                            import('./features/agent-definitions/pages/agent-definitions-page/agent-definitions-page.component').then(
                                (m) => m.AgentDefinitionsPageComponent
                            ),
                        canDeactivate: [UnsavedChangesGuard],
                        canActivate: [permissionGuard],
                        data: { permission: [ResourceCode.Agents, ActionCode.Read] },
                    },
                    // Legacy CrewAI routes. `**` only acts as a wildcard when it is the
                    // whole path, so it has to live in children — `path: 'projects/**'`
                    // would match the literal URL /projects/** and nothing else. Nesting
                    // it here also swallows any depth (/projects/12/edit) instead of
                    // carrying the leftover segments over to /agents.
                    {
                        path: 'projects',
                        children: [{ path: '**', redirectTo: '/agents' }],
                    },
                    {
                        path: 'staff',
                        redirectTo: '/agents',
                        pathMatch: 'full',
                    },
                    {
                        path: 'tools',
                        loadComponent: () =>
                            import('./features/tools/pages/tools-list-page/tools-list-page.component').then(
                                (m) => m.ToolsListPageComponent
                            ),
                        canActivate: [permissionGuard],
                        data: { permission: [ResourceCode.Tools, ActionCode.Read] },
                        children: [
                            {
                                path: '',
                                canActivate: [
                                    () => {
                                        const last = inject(LastVisitedTabService).get('/tools');
                                        return inject(Router).parseUrl(last ?? '/tools/custom');
                                    },
                                ],
                                children: [],
                            },
                            {
                                path: 'custom',
                                loadComponent: () =>
                                    import('./features/tools/pages/tools-list-page/components/tools-list/tools-list.component').then(
                                        (m) => m.ToolsListComponent
                                    ),
                                providers: [{ provide: TOOLS_LIST_PORT, useClass: CustomToolsPort }],
                            },
                            {
                                path: 'mcp',
                                loadComponent: () =>
                                    import('./features/tools/pages/tools-list-page/components/tools-list/tools-list.component').then(
                                        (m) => m.ToolsListComponent
                                    ),
                                providers: [{ provide: TOOLS_LIST_PORT, useClass: McpToolsPort }],
                            },
                        ],
                    },
                    {
                        path: 'flows',
                        loadComponent: () =>
                            import('./features/flows/pages/flows-list-page/flows-list-page.component').then(
                                (m) => m.FlowsListPageComponent
                            ),
                        canActivate: [permissionGuard],
                        data: { permission: [ResourceCode.Flows, ActionCode.Read] },
                        children: [
                            {
                                path: '',
                                canActivate: [
                                    () => {
                                        const last = inject(LastVisitedTabService).get('/flows');
                                        return inject(Router).parseUrl(last ?? '/flows/my');
                                    },
                                ],
                                children: [],
                            },
                            {
                                path: 'my',
                                loadComponent: () =>
                                    import('./features/flows/pages/flows-list-page/components/my-flows/my-flows.component').then(
                                        (m) => m.MyFlowsComponent
                                    ),
                            },
                            {
                                path: 'templates',
                                loadComponent: () =>
                                    import('./features/flows/pages/flows-list-page/components/flow-templates/flow-templates.component').then(
                                        (m) => m.FlowTemplatesComponent
                                    ),
                            },
                        ],
                    },
                    {
                        path: 'flows/templates/:slug',
                        loadComponent: () =>
                            import('./features/flows/pages/example-flow-page/example-flow-page.component').then(
                                (m) => m.ExampleFlowPageComponent
                            ),
                        canActivate: [permissionGuard],
                        data: { permission: [ResourceCode.Flows, ActionCode.Read] },
                        resolve: { executionTimeoutLimits: executionTimeoutLimitsResolver },
                    },
                    {
                        path: 'flows/:id',
                        loadComponent: () =>
                            import('./pages/flows-page/components/flow-visual-programming/flow-visual-programming.component').then(
                                (m) => m.FlowVisualProgrammingComponent
                            ),
                        canActivate: [permissionGuard],
                        data: { permission: [ResourceCode.Flows, ActionCode.Read] },
                        resolve: { executionTimeoutLimits: executionTimeoutLimitsResolver },
                        canDeactivate: [UnsavedChangesGuard],
                    },
                    {
                        path: 'graph/:graphId/session/:sessionId',
                        loadComponent: () =>
                            import('./pages/running-graph/pages/running-graph-page/running-graph-page.component').then(
                                (m) => m.RunningGraphComponent
                            ),
                        canActivate: [permissionGuard],
                        data: { permission: [ResourceCode.Flows, ActionCode.Read] },
                    },
                    {
                        path: 'knowledge-sources',
                        redirectTo: 'storage',
                        pathMatch: 'full',
                    },
                    {
                        path: 'storage',
                        loadComponent: () =>
                            import('./features/files/pages/files-list-page/files-list-page.component').then(
                                (m) => m.FilesListPageComponent
                            ),
                        children: [
                            {
                                path: '',
                                canActivate: [
                                    () => {
                                        const last = inject(LastVisitedTabService).get('/storage');
                                        const permissions = inject(PermissionsService);
                                        return inject(Router).parseUrl(
                                            last ?? permissions.resolveStorageTab() ?? permissions.resolveDefaultRoute()
                                        );
                                    },
                                ],
                                children: [],
                            },
                            // Component-less on purpose: FilesListPageComponent renders the tab pages
                            // itself (lazily, via @defer) so the Storage page can outlive a tab switch
                            // during a storage → knowledge drag. These routes own the URL and the guards.
                            {
                                path: FILES_TAB.KnowledgeSources,
                                canActivate: [storageTabGuard],
                                data: { permission: [ResourceCode.KnowledgeSources, ActionCode.Read] },
                                children: [],
                            },
                            {
                                path: FILES_TAB.Storage,
                                canActivate: [storageTabGuard],
                                data: { permission: [ResourceCode.Files, ActionCode.Read] },
                                children: [],
                            },
                            {
                                path: FILES_TAB.KeyValueTables,
                                canActivate: [storageTabGuard],
                                data: { permission: [ResourceCode.KeyValueTables, ActionCode.Read] },
                                children: [],
                            },
                        ],
                    },
                    {
                        path: 'venvs',
                        loadComponent: () =>
                            import('./features/virtual-environments/pages/venvs-list-page/venvs-list-page.component').then(
                                (m) => m.VenvsListPageComponent
                            ),
                        canActivate: [permissionGuard],
                        data: { permission: [ResourceCode.Venvs, ActionCode.Read] },
                    },
                    {
                        path: 'chats',
                        canActivate: [realtimeEnabledGuard],
                        loadComponent: () =>
                            import('./pages/chats-page/chats-page.component').then((m) => m.ChatsPageComponent),
                    },
                    {
                        // Not under `/chat`: nginx sends every `/chat/<anything>` to the chat service.
                        path: 'chat-bindings',
                        canActivate: [chatEnabledGuard, permissionGuard],
                        // On phones the chat area takes the whole width; its desk drawer opens the app navigation.
                        data: { permission: [ResourceCode.Chats, ActionCode.Read], [HIDE_SIDENAV_ON_PHONE]: true },
                        // The desk rail lives here, so moving between the pages below keeps it (and its focus).
                        loadComponent: () =>
                            import('./features/chat/pages/desks-shell/desks-shell.component').then(
                                (m) => m.DesksShellComponent
                            ),
                        children: [
                            // The desk rail lists every desk, so the bare path opens All desks.
                            { path: '', redirectTo: 'all', pathMatch: 'full' },
                            {
                                // The inbox across every binding: the workspace without a binding.
                                path: 'all',
                                loadComponent: () =>
                                    import('./features/chat/pages/chat-page/chat-page.component').then(
                                        (m) => m.ChatPageComponent
                                    ),
                            },
                            {
                                path: ':bindingId',
                                loadComponent: () =>
                                    import('./features/chat/pages/chat-page/chat-page.component').then(
                                        (m) => m.ChatPageComponent
                                    ),
                            },
                        ],
                    },
                    // The page lived here before `/chat-bindings`; `/chat` itself still reaches the SPA.
                    { path: 'chat', redirectTo: 'chat-bindings', pathMatch: 'full' },
                    {
                        path: 'sessions',
                        loadComponent: () =>
                            import('./features/flows/pages/global-sessions-list/global-sessions-list.component').then(
                                (m) => m.GlobalSessionsListComponent
                            ),
                        canActivate: [permissionGuard],
                        data: { permission: [ResourceCode.Flows, ActionCode.Read] },
                    },
                    {
                        path: 'recycle-bin',
                        loadChildren: () =>
                            import('./features/recycle-bin/recycle-bin.routes').then((m) => m.RECYCLE_BIN_ROUTES),
                    },
                    {
                        path: 'audit',
                        loadChildren: () => import('./features/audit/audit.routes').then((m) => m.AUDIT_ROUTES),
                    },
                    {
                        path: 'dashboard',
                        loadChildren: () =>
                            import('./features/dashboard/dashboard.routes').then((m) => m.DASHBOARD_ROUTES),
                    },
                    {
                        path: 'settings',
                        loadComponent: () =>
                            import('./features/configure-models/pages/settings-page/settings-page.component').then(
                                (m) => m.SettingsPageComponent
                            ),
                        canActivate: [settingsGuard],
                        children: [
                            {
                                path: '',
                                pathMatch: 'full',
                                canActivate: [settingsIndexGuard],
                                children: [],
                            },
                            {
                                path: 'quickstart',
                                loadComponent: () =>
                                    import('./features/configure-models/components/quickstart-section/quickstart-section.component').then(
                                        (m) => m.QuickstartSectionComponent
                                    ),
                                canActivate: [permissionGuard],
                                data: { permission: [ResourceCode.LlmConfigs, ActionCode.Create] },
                            },
                            {
                                path: 'ai-models',
                                loadComponent: () =>
                                    import('./features/configure-models/pages/ai-models-page/ai-models-page.component').then(
                                        (m) => m.AiModelsPageComponent
                                    ),
                                canActivate: [permissionGuard],
                                data: { permission: [ResourceCode.LlmConfigs, ActionCode.Read] },
                            },
                            {
                                path: 'webhook-triggers',
                                loadComponent: () =>
                                    import('./features/configure-models/components/webhook-triggers-section/webhook-triggers-section.component').then(
                                        (m) => m.WebhookTriggersSectionComponent
                                    ),
                                canActivate: [permissionGuard],
                                data: { permission: [ResourceCode.Webhooks, ActionCode.Read] },
                            },
                            {
                                path: 'voice',
                                loadComponent: () =>
                                    import('./features/configure-models/components/voice-settings-section/voice-settings-section.component').then(
                                        (m) => m.VoiceSettingsSectionComponent
                                    ),
                                canActivate: [realtimeEnabledGuard, permissionGuard],
                                data: { permission: [ResourceCode.Voice, ActionCode.Read] },
                            },
                            {
                                path: 'secrets',
                                loadComponent: () =>
                                    import('./features/configure-models/components/secrets-section/secrets-section.component').then(
                                        (m) => m.SecretsSectionComponent
                                    ),
                                canActivate: [secretsPermissionGuard],
                            },
                            {
                                // What plugins do in the active organization, for whoever may read its audit trail.
                                path: 'plugin-activity',
                                loadComponent: () =>
                                    import('./features/plugins/pages/plugin-activity-settings-page/plugin-activity-settings-page.component').then(
                                        (m) => m.PluginActivitySettingsPageComponent
                                    ),
                                canActivate: [pluginActivityPermissionGuard],
                            },
                        ],
                    },
                    {
                        // A plugin's own page, framed from the plugin's origin; everything below the identifier is
                        // the page's path. Only a plugin the caller may open in the active organization.
                        matcher: pluginPageMatcher,
                        canActivate: [availablePluginGuard],
                        loadComponent: () =>
                            import('./features/plugins/pages/plugin-host-page/plugin-host-page.component').then(
                                (m) => m.PluginHostPageComponent
                            ),
                    },
                    {
                        // The plugins the market sources list: anyone in an organization browses, a SuperAdmin installs.
                        path: 'plugin-store',
                        canActivate: [pluginsEnabledGuard],
                        children: [
                            {
                                path: '',
                                loadComponent: () =>
                                    import('./features/plugins/pages/plugin-store-page/plugin-store-page.component').then(
                                        (m) => m.PluginStorePageComponent
                                    ),
                            },
                            {
                                path: ':sourceId/:identifier',
                                loadComponent: () =>
                                    import('./features/plugins/pages/plugin-store-plugin-page/plugin-store-plugin-page.component').then(
                                        (m) => m.PluginStorePluginPageComponent
                                    ),
                            },
                        ],
                    },
                    {
                        path: 'workspace',
                        loadComponent: () =>
                            import('./features/role-base-access/pages/overview-page/overview.component').then(
                                (m) => m.OverviewComponent
                            ),
                        canActivate: [workspaceGuard],
                        children: [
                            {
                                path: '',
                                pathMatch: 'full',
                                canActivate: [workspaceIndexGuard],
                                children: [],
                            },
                            {
                                path: 'main',
                                loadComponent: () =>
                                    import('./features/role-base-access/pages/overview-page/main-tab/main-tab.component').then(
                                        (m) => m.MainTabComponent
                                    ),
                                canActivate: [superAdminGuard],
                            },
                            {
                                path: 'organizations',
                                loadComponent: () =>
                                    import('./features/role-base-access/pages/overview-page/organizations-tab/organizations-tab.component').then(
                                        (m) => m.OrganizationsTabComponent
                                    ),
                                canActivate: [workspacePermissionGuard],
                                data: { permission: [ResourceCode.Organizations, ActionCode.Read] },
                            },
                            {
                                path: 'users',
                                loadComponent: () =>
                                    import('./features/role-base-access/pages/overview-page/users-tab/users-tab.component').then(
                                        (m) => m.UsersTabComponent
                                    ),
                                canActivate: [workspacePermissionGuard],
                                data: { permission: [ResourceCode.Memberships, ActionCode.Read] },
                            },
                            {
                                path: 'roles',
                                loadComponent: () =>
                                    import('./features/role-base-access/pages/overview-page/roles-tab/roles-tab.component').then(
                                        (m) => m.RolesTabComponent
                                    ),
                                canActivate: [workspacePermissionGuard],
                                data: { permission: [ResourceCode.Roles, ActionCode.Read] },
                            },
                            {
                                path: 'api-keys',
                                loadComponent: () =>
                                    import('./features/role-base-access/pages/overview-page/api-keys-tab/api-keys-tab.component').then(
                                        (m) => m.ApiKeysTabComponent
                                    ),
                                canActivate: [workspacePermissionGuard],
                                data: { permission: [ResourceCode.ApiKeys, ActionCode.Read] },
                            },
                            {
                                // The active organization's limits, so the active organization's permission, not any org's.
                                path: 'spending-limits',
                                loadComponent: () =>
                                    import('./features/spending/spending-limits-tab/spending-limits-tab.component').then(
                                        (m) => m.SpendingLimitsTabComponent
                                    ),
                                canActivate: [permissionGuard],
                                data: { permission: [ResourceCode.Organizations, ActionCode.Update] },
                            },
                            {
                                path: 'plugins',
                                canActivate: [pluginsEnabledGuard, superAdminGuard],
                                children: [
                                    {
                                        path: '',
                                        loadComponent: () =>
                                            import('./features/plugins/pages/plugins-admin-page/plugins-admin-page.component').then(
                                                (m) => m.PluginsAdminPageComponent
                                            ),
                                    },
                                    {
                                        path: ':identifier',
                                        loadComponent: () =>
                                            import('./features/plugins/pages/plugin-admin-detail-page/plugin-admin-detail-page.component').then(
                                                (m) => m.PluginAdminDetailPageComponent
                                            ),
                                    },
                                ],
                            },
                            {
                                // Not under `plugins/`: there a segment is a plugin identifier.
                                path: 'plugin-market',
                                canActivate: [pluginsEnabledGuard, superAdminGuard],
                                loadComponent: () =>
                                    import('./features/plugins/pages/plugin-market-page/plugin-market-page.component').then(
                                        (m) => m.PluginMarketPageComponent
                                    ),
                                children: [
                                    { path: '', redirectTo: 'sources', pathMatch: 'full' },
                                    // The Store moved out of the administration, for everyone in an organization.
                                    { path: 'store', redirectTo: '/plugin-store', pathMatch: 'full' },
                                    {
                                        path: 'sources',
                                        loadComponent: () =>
                                            import('./features/plugins/pages/market-sources-page/market-sources-page.component').then(
                                                (m) => m.MarketSourcesPageComponent
                                            ),
                                    },
                                ],
                            },
                        ],
                    },
                    {
                        path: 'profile',
                        loadComponent: () =>
                            import('./features/role-base-access/pages/profile-page/profile-page.component').then(
                                (m) => m.ProfilePageComponent
                            ),
                        children: [
                            {
                                path: '',
                                redirectTo: 'overview',
                                pathMatch: 'full',
                            },
                            {
                                path: 'overview',
                                loadComponent: () =>
                                    import('./features/role-base-access/pages/profile-page/overview-tab/profile-overview-tab.component').then(
                                        (m) => m.ProfileOverviewTabComponent
                                    ),
                            },
                            {
                                path: 'api-keys',
                                loadComponent: () =>
                                    import('./features/role-base-access/pages/profile-page/api-keys-tab/profile-api-keys-tab.component').then(
                                        (m) => m.ProfileApiKeysTabComponent
                                    ),
                            },
                            {
                                path: 'settings',
                                loadComponent: () =>
                                    import('./features/role-base-access/pages/profile-page/settings-tab/settings-tab.component').then(
                                        (m) => m.SettingsTabComponent
                                    ),
                                children: [
                                    {
                                        path: '',
                                        redirectTo: 'general',
                                        pathMatch: 'full',
                                    },
                                    {
                                        path: 'general',
                                        loadComponent: () =>
                                            import('./features/role-base-access/pages/profile-page/settings-tab/sections/general/general-section.component').then(
                                                (m) => m.GeneralSectionComponent
                                            ),
                                    },
                                    {
                                        path: 'flow-editor',
                                        loadComponent: () =>
                                            import('./features/role-base-access/pages/profile-page/settings-tab/sections/flow-editor/flow-editor-section.component').then(
                                                (m) => m.FlowEditorSectionComponent
                                            ),
                                    },
                                    {
                                        path: 'shortcuts',
                                        loadComponent: () =>
                                            import('./features/role-base-access/pages/profile-page/settings-tab/sections/shortcuts/shortcuts-section.component').then(
                                                (m) => m.ShortcutsSectionComponent
                                            ),
                                    },
                                    {
                                        path: 'code',
                                        loadComponent: () =>
                                            import('./features/role-base-access/pages/profile-page/settings-tab/sections/code/code-section.component').then(
                                                (m) => m.CodeSectionComponent
                                            ),
                                    },
                                ],
                            },
                        ],
                    },
                ],
            },
            {
                path: '**',
                loadComponent: () =>
                    import('./pages/not-found-page/not-found-page.component').then((m) => m.NotFoundPageComponent),
            },
        ],
    },
];
