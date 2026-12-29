import { Component, computed, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';

import { ToolAutosaveStatus } from '../../../../utils/tool-autosave';

const NOT_SAVED_HINTS: Partial<Record<ToolAutosaveStatus, string>> = {
    invalid: 'Fix the highlighted fields to save.',
    declined: 'The change was not confirmed. Edit it again to save.',
};

/** The tool pane's quiet autosave status in its header: Saving… / Saved / Not saved (why, on hover). */
@Component({
    selector: 'app-tool-save-status',
    imports: [MatTooltip],
    templateUrl: './tool-save-status.component.html',
    styleUrls: ['./tool-save-status.component.scss'],
})
export class ToolSaveStatusComponent {
    readonly status = input.required<ToolAutosaveStatus>();
    /** The server's reason for a failed save. */
    readonly error = input<string | null>(null);

    protected readonly notSaved = computed(() => ['invalid', 'failed', 'declined'].includes(this.status()));
    protected readonly label = computed<string | null>(() => {
        switch (this.status()) {
            case 'idle':
                return null;
            case 'saving':
                return 'Saving…';
            case 'saved':
                return 'Saved';
            default:
                return 'Not saved';
        }
    });
    protected readonly hint = computed<string>(() => {
        const status = this.status();
        if (status === 'failed') return this.error() ?? "Couldn't save. Try again.";
        return NOT_SAVED_HINTS[status] ?? '';
    });
}
