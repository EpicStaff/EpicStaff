import { Provider } from '@angular/core';
import { APP_STORAGE } from '@shared/services';

import { AgentLabelsStorageService, SurfaceLabelsStorageService } from './services/agent-labels-storage.service';

export function provideAgentDefinitionsStorages(): Provider[] {
    return [
        { provide: APP_STORAGE, useExisting: AgentLabelsStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: SurfaceLabelsStorageService, multi: true },
    ];
}
