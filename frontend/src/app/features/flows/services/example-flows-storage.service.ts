import { inject, Injectable, signal } from '@angular/core';
import { StorageService } from '@shared/services';
import { Observable, of } from 'rxjs';
import { tap } from 'rxjs/operators';

import { ExampleFlowListItem } from '../models/example-flow.model';
import { ExampleFlowsApiService } from './example-flows-api.service';

@Injectable({ providedIn: 'root' })
export class ExampleFlowsStorageService implements StorageService {
    private readonly api = inject(ExampleFlowsApiService);

    private readonly examplesSignal = signal<ExampleFlowListItem[]>([]);
    private readonly loadedSignal = signal(false);

    public readonly examples = this.examplesSignal.asReadonly();
    public readonly isLoaded = this.loadedSignal.asReadonly();

    public loadExamples(forceRefresh = false): Observable<ExampleFlowListItem[]> {
        if (this.loadedSignal() && !forceRefresh) return of(this.examplesSignal());
        return this.api.list().pipe(
            tap((examples) => {
                this.examplesSignal.set(examples);
                this.loadedSignal.set(true);
            })
        );
    }

    public clear(): void {
        this.examplesSignal.set([]);
        this.loadedSignal.set(false);
    }
}
