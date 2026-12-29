import { Component, computed, DestroyRef, effect, inject, input, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';

import { Surface } from '../../../../../features/agent-definitions/models/surface.model';
import { SurfaceCatalogsStore } from '../../../../../features/agent-definitions/services/surface-catalogs-store.service';
import {
    surfaceFileRequestNoteEntries,
    SurfaceWithFileRows,
} from '../../../../core/helpers/surface-file-requests.util';
import { NodeModel } from '../../../../core/models/node.model';
import { InlineSurface } from '../../../../core/models/task-node.model';
import { FLOW_EDITOR_PREVIEW } from '../../../../core/providers/flow-editor-preview.token';
import { FlowService } from '../../../../services/flow.service';
import { FlowFileAccessStore } from '../../../../services/flow-file-access.store';
import { SurfaceFileRequestsNoteComponent } from '../surface-file-requests-note/surface-file-requests-note.component';

/** The node's own surface has no name of its own; the note's "Asked by" shows this for it. */
const OWN_SURFACE_NAME = "This node's own surface";

/**
 * The surface file requests note of an open agent or task panel: what the surfaces picked in its Surface field and
 * its local surface ask for (unsaved edits included), against the unsaved flow's rows. A surface row names its file
 * by id, so its path comes from the storage tree, as in the Flow files dialog; until the tree has answered (or when it
 * fails) nothing is shown, so a wrong "no access" never appears. A flow row the reader may view carries its path. A version preview holds
 * no Flow files, so it shows nothing there. Where the summary of the saved flow says access the reader can't see changes
 * what the saved node is given on a path, the note says so for that path, without naming it.
 */
@Component({
    selector: 'app-panel-surface-file-requests-note',
    imports: [SurfaceFileRequestsNoteComponent],
    providers: [SurfaceCatalogsStore],
    // No box of its own: the note (empty when it has nothing to say) is the field's item, so no gap is left.
    styles: ':host { display: contents; }',
    template: `
        @if (!isPreview) {
            <app-surface-file-requests-note
                [surfaceFileRequests]="surfaceFileRequests()"
                [pathsAffectedByHidden]="pathsAffectedByHidden()"
                [flowId]="flowId()"
                [nodeId]="node().nodeUuid"
            />
        }
    `,
})
export class PanelSurfaceFileRequestsNoteComponent {
    /** The agent or task node of the panel. */
    readonly node = input.required<NodeModel>();
    /** The open flow; null when not known. */
    readonly flowId = input.required<number | null>();
    /** Every surface the panel loaded. */
    readonly surfaces = input.required<readonly Surface[]>();
    readonly selectedSurfaceIds = input.required<readonly number[]>();
    readonly inlineSurface = input.required<InlineSurface | null>();

    private readonly isStorageTreeLoaded = signal(false);

    private readonly askingSurfaces = computed<SurfaceWithFileRows[]>(() => {
        const surfaceById = new Map(this.surfaces().map((surface) => [surface.id, surface]));
        const inlineSurface = this.inlineSurface();
        return [
            ...this.selectedSurfaceIds().flatMap((id) => surfaceById.get(id) ?? []),
            ...(inlineSurface ? [{ name: OWN_SURFACE_NAME, storage_items: inlineSurface.storage_items }] : []),
        ];
    });

    private readonly asksForFiles = computed(() =>
        this.askingSurfaces().some((surface) => surface.storage_items.some((row) => row.storage_file !== null))
    );

    protected readonly surfaceFileRequests = computed(() => {
        if (!this.asksForFiles() || !this.isStorageTreeLoaded()) return [];
        const storageFileMeta = this.catalogs.storageFileMeta();
        // A row the reader can't view carries only its file's name, not its path: it never counts as given.
        const flowFiles = this.flowService
            .storageFilePermissions()
            .filter((row) => row.storage_file !== null)
            .map((row) => ({ path: row.reference_names?.storage_file ?? '', actions: row.actions }));
        return surfaceFileRequestNoteEntries(
            this.askingSurfaces(),
            flowFiles,
            (storageFileId) => storageFileMeta.get(storageFileId)?.path ?? null
        );
    });

    /** The paths where, as of the last save, access the reader can't see changes what the node is given. */
    protected readonly pathsAffectedByHidden = computed(() => {
        const { type, backendId } = this.node();
        if (backendId === null) return [];
        return this.fileAccess
            .surfaceFileRequests(type, backendId)
            .filter((request) => request.affected_by_hidden === true)
            .map((request) => request.reference_names.storage_file);
    });

    protected readonly isPreview = inject(FLOW_EDITOR_PREVIEW);
    private readonly flowService = inject(FlowService);
    private readonly fileAccess = inject(FlowFileAccessStore);
    private readonly catalogs = inject(SurfaceCatalogsStore);
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        // The storage tree is loaded once, and only when a surface asks for a file.
        effect(() => {
            if (this.isPreview || !this.asksForFiles()) return;
            untracked(() =>
                this.catalogs
                    .loadStorageTree()
                    .pipe(takeUntilDestroyed(this.destroyRef))
                    // Without the tree the paths are not known: the note stays hidden.
                    .subscribe({ next: () => this.isStorageTreeLoaded.set(true), error: () => undefined })
            );
        });
    }
}
