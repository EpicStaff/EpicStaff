import { Provider } from '@angular/core';
import { APP_STORAGE } from '@shared/services';

import { ExampleFlowLabelsStorageService } from './services/example-flow-labels-storage.service';
import { ExampleFlowsStorageService } from './services/example-flows-storage.service';
import { FlowsStorageService } from './services/flows-storage.service';
import { LabelsStorageService } from './services/labels-storage.service';

export function provideFlowsStorages(): Provider[] {
    return [
        { provide: APP_STORAGE, useExisting: LabelsStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: FlowsStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: ExampleFlowsStorageService, multi: true },
        { provide: APP_STORAGE, useExisting: ExampleFlowLabelsStorageService, multi: true },
    ];
}
