import { computed, inject, Injectable, signal } from '@angular/core';
import { LabelDto, LabelTreeNode } from '@shared/models';
import { LabelsStore, StorageService } from '@shared/services';
import { Observable, of, throwError } from 'rxjs';
import { catchError, map, tap } from 'rxjs/operators';

import { ExampleFlowLabel } from '../models/example-flow.model';
import { ExampleFlowsApiService } from './example-flows-api.service';

type LabelFilter = 'all' | 'unlabeled' | number;

/**
 * The catalog's labels for the read-only label sidebar of the Templates tab: flat, in catalog order, with an active
 * filter of their own. Nobody can change them, so the write methods only error; a read-only sidebar never calls them.
 */
@Injectable({ providedIn: 'root' })
export class ExampleFlowLabelsStorageService implements LabelsStore, StorageService {
    private readonly api = inject(ExampleFlowsApiService);

    private readonly labelsSignal = signal<LabelDto[]>([]);
    private readonly loadedSignal = signal(false);
    private readonly activeLabelFilterSignal = signal<LabelFilter>('all');

    public readonly labels = this.labelsSignal.asReadonly();
    public readonly activeLabelFilter = this.activeLabelFilterSignal.asReadonly();
    // Catalog order, not by name: the catalog decides it.
    public readonly labelTree = computed<LabelTreeNode[]>(() =>
        this.labelsSignal().map((label) => ({ ...label, children: [] }))
    );

    public loadLabels(forceRefresh = false): Observable<LabelDto[]> {
        if (this.loadedSignal() && !forceRefresh) return of(this.labelsSignal());
        return this.api.labels().pipe(
            map((labels) => labels.map(toLabelDto)),
            tap((labels) => {
                this.labelsSignal.set(labels);
                this.loadedSignal.set(true);
            }),
            catchError(() => of([]))
        );
    }

    public createLabel(): Observable<LabelDto> {
        return readOnlyError();
    }

    public renameLabel(): Observable<LabelDto> {
        return readOnlyError();
    }

    public deleteLabel(): Observable<void> {
        return readOnlyError();
    }

    public setActiveLabelFilter(filter: LabelFilter): void {
        this.activeLabelFilterSignal.set(filter);
    }

    public clear(): void {
        this.labelsSignal.set([]);
        this.loadedSignal.set(false);
        this.activeLabelFilterSignal.set('all');
    }
}

function toLabelDto(label: ExampleFlowLabel): LabelDto {
    return {
        id: label.id,
        name: label.name,
        parent: null,
        full_path: label.name,
        created_at: '',
        metadata: { color: label.color },
    };
}

function readOnlyError(): Observable<never> {
    return throwError(() => new Error('Catalog labels are read-only.'));
}
