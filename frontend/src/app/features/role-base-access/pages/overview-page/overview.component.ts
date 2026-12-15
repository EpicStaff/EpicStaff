import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { RouteTab, RouteTabsComponent } from '@shared/components';
import { HideInlineSubtitleOnOverflowDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';

@Component({
    selector: 'app-overview',
    templateUrl: './overview.component.html',
    styleUrls: ['./overview.component.scss'],
    imports: [RouterOutlet, HideInlineSubtitleOnOverflowDirective, RouteTabsComponent],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class OverviewComponent {
    private readonly permissionsService = inject(PermissionsService);
    private readonly configService = inject(ConfigService);

    protected readonly tabs: RouteTab[] = [
        {
            routerLink: 'main',
            icon: 'home',
            label: 'Main',
            isPermitted: () => this.permissionsService.isSuperadmin,
        },
        {
            routerLink: 'organizations',
            icon: 'buildings',
            label: 'Organizations',
            isPermitted: () => this.permissionsService.canInAnyOrg(ResourceCode.Organizations, ActionCode.Read),
        },
        {
            routerLink: 'users',
            icon: 'profile',
            label: 'Users',
            isPermitted: () => this.permissionsService.canInAnyOrg(ResourceCode.Memberships, ActionCode.Read),
        },
        {
            routerLink: 'roles',
            icon: 'briefcase',
            label: 'Roles',
            isPermitted: () => this.permissionsService.canInAnyOrg(ResourceCode.Roles, ActionCode.Read),
        },
        {
            routerLink: 'api-keys',
            icon: 'key',
            label: 'API Keys',
            isPermitted: () => this.permissionsService.canInAnyOrg(ResourceCode.ApiKeys, ActionCode.Read),
        },
        {
            routerLink: 'spending-limits',
            iconClass: 'ti ti-coin',
            label: 'Spending Limits',
            isPermitted: () => this.permissionsService.can(ResourceCode.Organizations, ActionCode.Update),
        },
        {
            routerLink: 'plugins',
            iconClass: 'ti ti-puzzle',
            label: 'Plugins',
            isPermitted: () => this.configService.isPluginsEnabled && this.permissionsService.isSuperadmin,
        },
        {
            routerLink: 'plugin-market',
            iconClass: 'ti ti-building-store',
            label: 'Plugin market',
            isPermitted: () => this.configService.isPluginsEnabled && this.permissionsService.isSuperadmin,
        },
    ];
}
