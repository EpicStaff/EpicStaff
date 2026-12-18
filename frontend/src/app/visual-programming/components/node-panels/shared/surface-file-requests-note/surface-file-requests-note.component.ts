import { Component, computed, inject, input } from '@angular/core';
import { WarningNoteComponent } from '@shared/components';

import { SurfaceFileRequestNoteEntry } from '../../../../core/helpers/surface-file-requests.util';
import { FLOW_FILE_ACTION_LABEL, FlowFileAction } from '../../../../core/models/flow-files.model';
import { FlowFilesDialogService } from '../../../../services/flow-files-dialog.service';

export type { SurfaceFileRequestNoteEntry } from '../../../../core/helpers/surface-file-requests.util';

/**
 * Under the Surface field of an agent or task node: what its surfaces ask for that the flow does not give. A file or
 * folder the flow gives nothing of is a warning, with a link to the flow files; one it gives less of is a quiet note.
 * Nothing when the flow gives all that is asked.
 */
@Component({
    selector: 'app-surface-file-requests-note',
    imports: [WarningNoteComponent],
    template: `
        @if (noAccessSentences().length > 0) {
            <app-warning-note>
                <div class="no-access">
                    @for (sentence of noAccessSentences(); track $index) {
                        <span>{{ sentence }}</span>
                    }
                    <button
                        type="button"
                        class="no-access__link"
                        (click)="openFlowFiles()"
                    >
                        Open flow files
                    </button>
                </div>
            </app-warning-note>
        }
        @if (lessGivenLines().length > 0) {
            <p class="less-given text-body-small">
                <span>In this flow the agent gets less than its surfaces ask.</span>
                @for (line of lessGivenLines(); track $index) {
                    <span>{{ line }}</span>
                }
            </p>
        }
    `,
    styleUrls: ['./surface-file-requests-note.component.scss'],
})
export class SurfaceFileRequestsNoteComponent {
    readonly surfaceFileRequests = input.required<readonly SurfaceFileRequestNoteEntry[]>();

    protected readonly noAccessSentences = computed(() =>
        this.surfaceFileRequests()
            .filter((entry) => entry.givenActions.length === 0)
            .map((entry) => {
                const asker =
                    entry.surfaceName === null ? "This node's own surface" : `The surface ${entry.surfaceName}`;
                return `This flow gives the agent no access to "${entry.path}". ${asker} asks for ${labels(entry.requestedActions)}.`;
            })
    );

    protected readonly lessGivenLines = computed(() =>
        this.surfaceFileRequests()
            .filter(
                (entry) => entry.givenActions.length > 0 && entry.givenActions.length < entry.requestedActions.length
            )
            .map(
                (entry) =>
                    `"${entry.path}": asks ${labels(entry.requestedActions)}; gets ${labels(entry.givenActions)}.`
            )
    );

    private readonly flowFilesDialog = inject(FlowFilesDialogService);

    protected openFlowFiles(): void {
        this.flowFilesDialog.open();
    }
}

function labels(actions: readonly FlowFileAction[]): string {
    return actions.map((action) => FLOW_FILE_ACTION_LABEL[action]).join(', ');
}
