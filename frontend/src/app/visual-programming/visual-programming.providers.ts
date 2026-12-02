import { Provider } from '@angular/core';
import { APP_STORAGE } from '@shared/services';

import { CdtExplanationCacheService } from './services/cdt-explanation-cache.service';
import { WebhookTriggerStatesStorageService } from './services/webhook-trigger-states-storage.service';

export function provideVisualProgrammingStorages(): Provider[] {
    return [
        { provide: APP_STORAGE, useExisting: CdtExplanationCacheService, multi: true },
        { provide: APP_STORAGE, useExisting: WebhookTriggerStatesStorageService, multi: true },
    ];
}
