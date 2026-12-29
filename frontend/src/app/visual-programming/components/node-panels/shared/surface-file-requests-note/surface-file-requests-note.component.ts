import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, inject, input, linkedSignal } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import { SurfaceFileRequestNoteEntry } from '../../../../core/helpers/surface-file-requests.util';
import {
    FLOW_FILE_ACTION_ICON,
    FLOW_FILE_ACTION_LABEL,
    FlowFileAction,
} from '../../../../core/models/flow-files.model';
import { FlowFilesDialogService } from '../../../../services/flow-files-dialog.service';

export type { SurfaceFileRequestNoteEntry } from '../../../../core/helpers/surface-file-requests.util';

/** A file or folder the flow gives the agent nothing or less of than its surfaces ask: a row of the table. */
interface MissingFileRow {
    path: string;
    askedBy: string;
    askedActions: readonly AskedAction[];
}

/** One asked permission of a row: bright when the flow does not give it, dimmed when it does. */
interface AskedAction {
    icon: string;
    isGiven: boolean;
    /** The hover text and the icon's accessible name. */
    hint: string;
}

/**
 * Under the Surface field of an agent or task node: what its surfaces ask for that the flow does not give. A header
 * counts the files and folders the flow gives nothing or less of; opened, a table lists them with the surfaces that ask
 * and an icon per asked permission. Whether it is open is kept in the browser per flow and node. A path in
 * `pathsAffectedByHidden` gets a quiet line saying that access the reader can't see changes what is given there; with
 * no table row such lines show alone. Nothing when the flow gives all that is asked and nothing hidden changes it.
 */
@Component({
    selector: 'app-surface-file-requests-note',
    imports: [AppSvgIconComponent, MatTooltip, NgTemplateOutlet],
    template: `
        @if (rows().length > 0) {
            <div class="note">
                <div class="note__header">
                    <button
                        type="button"
                        class="note__toggle text-body-small-large"
                        [attr.aria-expanded]="isOpen()"
                        (click)="toggle()"
                    >
                        <app-svg-icon
                            class="note__chevron"
                            [class.note__chevron--open]="isOpen()"
                            icon="chevron-right"
                            size="12px"
                        />
                        <span>{{ header() }}</span>
                    </button>
                    <button
                        type="button"
                        class="note__link text-body-small"
                        (click)="openFlowFiles()"
                    >
                        Open flow files
                    </button>
                </div>
                @if (isOpen()) {
                    <table class="note__table text-body-small">
                        <thead>
                            <tr>
                                <th scope="col">File</th>
                                <th scope="col">Asked by</th>
                                <th scope="col">Asks for</th>
                            </tr>
                        </thead>
                        <tbody>
                            @for (row of rows(); track row.path) {
                                <tr>
                                    <td>{{ row.path }}</td>
                                    <td>{{ row.askedBy }}</td>
                                    <td>
                                        <span class="note__actions">
                                            @for (action of row.askedActions; track action.icon) {
                                                <span
                                                    class="note__action"
                                                    [class.note__action--given]="action.isGiven"
                                                    role="img"
                                                    [attr.aria-label]="action.hint"
                                                    [matTooltip]="action.hint"
                                                >
                                                    <!-- Not app-svg-icon: it carries its own aria-label attribute. -->
                                                    <svg aria-hidden="true">
                                                        <use [attr.href]="'#icon-' + action.icon" />
                                                    </svg>
                                                </span>
                                            }
                                        </span>
                                    </td>
                                </tr>
                            }
                        </tbody>
                    </table>
                    <ng-container [ngTemplateOutlet]="affectedLines" />
                }
            </div>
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

    protected readonly rows = computed<MissingFileRow[]>(() =>
        this.surfaceFileRequests()
            .filter((entry) => entry.givenActions.length < entry.requestedActions.length)
            .map((entry) => ({
                path: entry.path,
                askedBy: entry.surfaceNames.join(', '),
                askedActions: entry.requestedActions.map((action) => askedAction(action, entry.givenActions)),
            }))
    );

    protected readonly header = computed(() => {
        const count = this.rows().length;
        return `${count} ${count === 1 ? 'file' : 'files'}: the agent gets less than its surfaces ask`;
    });

    protected readonly affectedByHiddenLines = computed(() => {
        const affectedPaths = new Set(this.pathsAffectedByHidden());
        return this.surfaceFileRequests()
            .filter((entry) => affectedPaths.has(entry.path))
            .map((entry) => `"${entry.path}": Affected by access you can't see`);
    });

    private readonly flowFilesDialog = inject(FlowFilesDialogService);

    protected toggle(): void {
        const isOpen = !this.isOpen();
        this.isOpen.set(isOpen);
        writeOpenState(this.openStateKey(), isOpen);
    }

    protected openFlowFiles(): void {
        this.flowFilesDialog.open();
    }
}

function askedAction(action: FlowFileAction, givenActions: readonly FlowFileAction[]): AskedAction {
    const isGiven = givenActions.includes(action);
    return {
        icon: FLOW_FILE_ACTION_ICON[action],
        isGiven,
        hint: `${FLOW_FILE_ACTION_LABEL[action]} — the flow ${isGiven ? 'gives' : 'does not give'} it`,
    };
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
