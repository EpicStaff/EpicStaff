import { computed, Injectable, signal } from '@angular/core';
import { buildLabelTree, LabelColor, LabelDto, LabelTreeNode, PatchLabelRequest } from '@shared/models';
import { Observable, of } from 'rxjs';
import { catchError, finalize, shareReplay, tap } from 'rxjs/operators';

import { LabelsApi, LabelsStore } from './labels-store.token';
import { StorageService } from './storage-service.interface';

/**
 * Reusable labels store. Feature-specific storage services extend this class
 * and only need to expose the HTTP api (matching {@link LabelsApi}). All state
 * management (signals, tree, cache, cascade delete) lives here
 */
@Injectable()
export abstract class BaseLabelsStore implements LabelsStore, StorageService {
    protected abstract readonly api: LabelsApi;

    private labelsSignal = signal<LabelDto[]>([]);
    private labelsLoaded = signal<boolean>(false);
    private labelsRequest$: Observable<LabelDto[]> | null = null;
    private activeLabelFilterSignal = signal<'all' | 'unlabeled' | number>('all');

    public readonly labels = this.labelsSignal.asReadonly();
    public readonly isLabelsLoaded = this.labelsLoaded.asReadonly();
    public readonly activeLabelFilter = this.activeLabelFilterSignal.asReadonly();

    public readonly labelTree = computed<LabelTreeNode[]>(() => buildLabelTree(this.labelsSignal()));

    public loadLabels(forceRefresh = false): Observable<LabelDto[]> {
        if (this.labelsLoaded() && !forceRefresh) {
            return of(this.labelsSignal());
        }
        if (this.labelsRequest$ && !forceRefresh) {
            return this.labelsRequest$;
        }

        this.labelsRequest$ = this.api.getLabels().pipe(
            tap((labels) => {
                this.labelsSignal.set(labels);
                this.labelsLoaded.set(true);
            }),
            finalize(() => (this.labelsRequest$ = null)),
            shareReplay(1),
            catchError(() => {
                this.labelsLoaded.set(false);
                return of([]);
            })
        );
        return this.labelsRequest$;
    }

    public createLabel(name: string, parentId?: number | null, color?: LabelColor): Observable<LabelDto> {
        return this.api
            .createLabel({
                name,
                parent: parentId ?? null,
                metadata: { color: color ?? LabelColor.Default },
            })
            .pipe(
                tap((newLabel) => {
                    this.labelsSignal.set([...this.labelsSignal(), newLabel]);
                })
            );
    }

    public renameLabel(id: number, name: string, color?: LabelColor): Observable<LabelDto> {
        const label = this.labelsSignal().find((l) => l.id === id);
        if (!label) {
            throw new Error(`Label with id ${id} not found`);
        }

        const patchData: PatchLabelRequest = {
            metadata: { color: color ?? LabelColor.Default },
        };
        if (name !== label.name) {
            patchData.name = name;
        }

        return this.api.patchLabel(id, patchData).pipe(
            tap((updatedLabel) => {
                const current = this.labelsSignal();
                const oldPath = current.find((l) => l.id === id)?.full_path ?? label.full_path;
                const descendants = this.withDescendants(id);
                this.labelsSignal.set(
                    current.map((l) => {
                        if (l.id === id) return updatedLabel;
                        if (!descendants.has(l.id)) return l;
                        return { ...l, full_path: updatedLabel.full_path + l.full_path.slice(oldPath.length) };
                    })
                );
            })
        );
    }

    public updateLabelColor(id: number, color: LabelColor): Observable<LabelDto> {
        return this.api.patchLabel(id, { metadata: { color } }).pipe(
            tap((updatedLabel) => {
                const current = this.labelsSignal();
                this.labelsSignal.set(current.map((l) => (l.id === id ? updatedLabel : l)));
            })
        );
    }

    public deleteLabel(id: number): Observable<void> {
        return this.api.deleteLabel(id).pipe(
            tap(() => {
                const deletedIds = this.withDescendants(id);
                this.labelsSignal.update((labels) => labels.filter((l) => !deletedIds.has(l.id)));
                const activeFilter = this.activeLabelFilterSignal();
                if (typeof activeFilter === 'number' && deletedIds.has(activeFilter)) {
                    this.activeLabelFilterSignal.set('all');
                }
            })
        );
    }

    public setActiveLabelFilter(filter: 'all' | 'unlabeled' | number): void {
        this.activeLabelFilterSignal.set(filter);
    }

    public clear(): void {
        this.labelsSignal.set([]);
        this.labelsLoaded.set(false);
        this.labelsRequest$ = null;
        this.activeLabelFilterSignal.set('all');
    }

    /** The label's id and those of its child labels, at any depth. */
    private withDescendants(id: number): Set<number> {
        const ids = new Set<number>([id]);
        // Iterating a Set also visits the ids added on the way.
        for (const parentId of ids) {
            for (const label of this.labelsSignal()) {
                if (label.parent === parentId) ids.add(label.id);
            }
        }
        return ids;
    }
}
