import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ConfigService } from '../../services/config';

/** `REALTIME_ENABLED` off means no realtime service behind nginx, so the voice pages must not exist either. */
export const realtimeEnabledGuard: CanActivateFn = () =>
    inject(ConfigService).isRealtimeEnabled ||
    inject(Router).parseUrl(inject(PermissionsService).resolveDefaultRoute());
