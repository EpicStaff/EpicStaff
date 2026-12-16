import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';

export const dashboardEnabledGuard: CanActivateFn = () =>
    inject(ConfigService).isDashboardEnabled ||
    inject(Router).parseUrl(inject(PermissionsService).resolveDefaultRoute());
