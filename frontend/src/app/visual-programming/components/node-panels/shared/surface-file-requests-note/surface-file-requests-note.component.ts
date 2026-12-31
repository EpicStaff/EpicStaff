import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, inject, input, linkedSignal } from '@angular/core';
import { AFFECTED_BY_HIDDEN_ACCESS_TEXT } from '@shared/constants';

import { SurfaceFileRequestNoteEntry } from '../../../../core/helpers/surface-file-requests.util';
import { FlowFilesDialogService } from '../../../../services/flow-files-dialog.service';
import {
    MissingFileAccessRow,
    MissingFileAccessWarningComponent,
} from '../missing-file-access-warning/missing-file-access-warning.component';

export type { SurfaceFileRequestNoteEntry } from '../../../../core/helpers/surface-file-requests.util';

/**
 * Under the Surface field of an agent or task node: what its surfaces ask for that the flow does not give. A header
 * counts the folders and files the flow gives nothing or less of; opened, a table lists them with the surfaces that
 * ask and their asked permissions. Whether it is open is kept in the browser per flow and node. A listed path in
 * `pathsAffectedByHidden` says in its row that access the reader can't see changes what is given there; such a path
 * with no row gets a quiet line, shown alone when there is no row at all. Nothing when the flow gives all that is
 * asked and nothing hidden changes it.
 */
@Component({
    selector: 'app-surface-file-requests-note',
    imports: [MissingFileAccessWarningComponent, NgTemplateOutlet],
    template: `
        @if (rows().length > 0) {
            <app-missing-file-access-warning
                [title]="header()"
                [rows]="rows()"
                [open]="isOpen()"
                (openChange)="setOpen($event)"
            >
                <button
                    missingFileAccessHeaderAction
                    type="button"
                    class="link text-body-small"
                    (click)="openFlowFiles()"
                >
                    Open flow files
                </button>
                <ng-container [ngTemplateOutlet]="affectedLines" />
            </app-missing-file-access-warning>
        } @else {
            <ng-container [ngTemplateOutlet]="affectedLines" />
        }
        <ng-template #affectedLines>
            @if (affectedByHiddenLines().length > 0) {
                <p class="affected text-body-small">
                    @for (line of affectedByHiddenLines(); track line) {
                        <span>{{ line }}</span>
                    }
                </p>
            }
        </ng-template>
    `,
    styleUrls: ['./surface-file-requests-note.component.scss'],
})
export class SurfaceFileRequestsNoteComponent {
    readonly surfaceFileRequests = input.required<readonly SurfaceFileRequestNoteEntry[]>();
    /** Paths where access the reader can't see changes what the agent is given. */
    readonly pathsAffectedByHidden = input<readonly string[]>([]);
    /** The open flow; null when not known, then the open state is not kept. */
    readonly flowId = input.required<number | null>();
    /** The node's stable id (its uuid); null when not known, then the open state is not kept. */
    readonly nodeId = input.required<string | null>();

    private readonly openStateKey = computed(() => {
        const flowId = this.flowId();
        const nodeId = this.nodeId();
        return flowId === null || nodeId === null ? null : `flow-file-note-open:${flowId}:${nodeId}`;
    });

    /** Read again from the browser for each node; collapsed when nothing is kept. */
    protected readonly isOpen = linkedSignal(() => readOpenState(this.openStateKey()));

    protected readonly rows = computed<MissingFileAccessRow[]>(() => {
        const affectedPaths = new Set(this.pathsAffectedByHidden());
        return this.surfaceFileRequests()
            .filter(isGivenLess)
            .map((entry) => ({
                path: entry.path,
                askedBy: entry.surfaceNames,
                requestedActions: entry.requestedActions,
                givenActions: entry.givenActions,
                affectedByHidden: affectedPaths.has(entry.path),
            }));
    });

    protected readonly header = computed(() => {
        const folderCount = this.rows().filter((row) => row.path.endsWith('/')).length;
        const fileCount = this.rows().length - folderCount;
        const parts = [countLabel(folderCount, 'folder', 'folders'), countLabel(fileCount, 'file', 'files')];
        return `${parts.filter((part) => part !== null).join(' and ')}: the agent gets less than its surfaces ask`;
    });

    /** Paths given all that is asked yet affected by access the reader can't see: they have no row to tell it in. */
    protected readonly affectedByHiddenLines = computed(() => {
        const affectedPaths = new Set(this.pathsAffectedByHidden());
        return this.surfaceFileRequests()
            .filter((entry) => affectedPaths.has(entry.path) && !isGivenLess(entry))
            .map((entry) => `"${entry.path}": ${AFFECTED_BY_HIDDEN_ACCESS_TEXT}`);
    });

    private readonly flowFilesDialog = inject(FlowFilesDialogService);

    protected setOpen(isOpen: boolean): void {
        this.isOpen.set(isOpen);
        writeOpenState(this.openStateKey(), isOpen);
    }

    protected openFlowFiles(): void {
        this.flowFilesDialog.open();
    }
}

function isGivenLess(entry: SurfaceFileRequestNoteEntry): boolean {
    return entry.givenActions.length < entry.requestedActions.length;
}

/** "2 folders", "1 file"; null for none, so a zero part is left out. */
function countLabel(count: number, singular: string, plural: string): string | null {
    return count === 0 ? null : `${count} ${count === 1 ? singular : plural}`;
}

/** A blocked storage keeps nothing: the note starts collapsed. */
function readOpenState(key: string | null): boolean {
    if (key === null) return false;
    try {
        return localStorage.getItem(key) === '1';
    } catch {
        return false;
    }
}

function writeOpenState(key: string | null, isOpen: boolean): void {
    if (key === null) return;
    try {
        if (isOpen) localStorage.setItem(key, '1');
        else localStorage.removeItem(key);
    } catch {
        // A blocked storage keeps nothing; the note stays as the user set it until the panel closes.
    }
}
