import { Routes } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { permissionGuard } from '../../core/guards/workspace.guard';
import { DashboardTab } from './constants/dashboard-tabs';
import { dashboardEnabledGuard } from './guards/dashboard-enabled.guard';

export const DASHBOARD_ROUTES: Routes = [
    {
        path: '',
        loadComponent: () => import('./dashboard-page.component').then((m) => m.DashboardPageComponent),
        canActivate: [dashboardEnabledGuard, permissionGuard],
        data: { permission: [ResourceCode.Dashboard, ActionCode.Read] },
        children: [
            { path: '', redirectTo: DashboardTab.Overview, pathMatch: 'full' },
            {
                path: DashboardTab.Overview,
                loadComponent: () =>
                    import('./tabs/overview-tab/dashboard-overview-tab.component').then(
                        (m) => m.DashboardOverviewTabComponent
                    ),
            },
            {
                path: DashboardTab.Sessions,
                loadComponent: () =>
                    import('./tabs/sessions-tab/dashboard-sessions-tab.component').then(
                        (m) => m.DashboardSessionsTabComponent
                    ),
            },
            {
                path: DashboardTab.Tokens,
                loadComponent: () =>
                    import('./tabs/tokens-tab/dashboard-tokens-tab.component').then(
                        (m) => m.DashboardTokensTabComponent
                    ),
            },
        ],
    },
];
