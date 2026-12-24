import { inject, Injectable } from '@angular/core';
import { BaseLabelsStore } from '@shared/services';

import { AgentLabelsApiService, SurfaceLabelsApiService } from './agent-labels-api.service';

/** Labels of agents; all state lives in BaseLabelsStore. */
@Injectable({ providedIn: 'root' })
export class AgentLabelsStorageService extends BaseLabelsStore {
    protected readonly api = inject(AgentLabelsApiService);
}

/** Labels of shared surfaces; all state lives in BaseLabelsStore. */
@Injectable({ providedIn: 'root' })
export class SurfaceLabelsStorageService extends BaseLabelsStore {
    protected readonly api = inject(SurfaceLabelsApiService);
}
