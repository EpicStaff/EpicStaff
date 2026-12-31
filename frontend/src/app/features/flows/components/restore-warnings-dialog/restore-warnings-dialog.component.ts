import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, Inject } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, DialogShellComponent } from '@shared/components';
import { StorageGrant } from '@shared/utils';

import { RestoreWarning } from '../../models/graph.model';
import { isCappedWarning, RestoreWarningKinds, restoreWarningKinds } from '../../utils/restore-warning-kinds.util';

export interface RestoreWarningsDialogData {
    warnings: RestoreWarning[];
    /** Where the warnings come from: an actual restore (default) or a read-only version preview. */
    context?: 'restore' | 'preview';
}

const GRANT_LABELS: Record<StorageGrant, string> = { read: 'Read', write: 'Write', delete: 'Delete' };
const CODE_SLOT_LABELS: Record<string, string> = {
    pre_python_code: 'pre-computation',
    post_python_code: 'post-computation',
};

const CAPPED_ONLY_MESSAGE =
    "Flow restored successfully, but some storage permissions of the restored code were unticked because you don't have the matching Files permissions.";
const CAPPED_CLAUSE = "some storage permissions were unticked because you don't have the matching Files permissions";
const BINNED_MESSAGE =
    'Flow restored successfully, but some of its dependencies are in the recycle bin. Restore them or choose others for the affected nodes to work.';
const BINNED_PREVIEW_MESSAGE =
    "Some dependencies of this version are in the recycle bin. Affected nodes don't work until you restore them or choose others.";

@Component({
    selector: 'app-restore-warnings-dialog',
    imports: [NgTemplateOutlet, AppSvgIconComponent, ButtonComponent, DialogShellComponent, MatTooltip],
    templateUrl: './restore-warnings-dialog.component.html',
    styleUrl: './restore-warnings-dialog.component.scss',
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RestoreWarningsDialogComponent {
    constructor(
        public dialogRef: DialogRef<number | undefined>,
        @Inject(DIALOG_DATA) public data: RestoreWarningsDialogData
    ) {}

    protected get title(): string {
        const { capped, binned, missing } = this.kinds;
        if (binned && !missing) return 'Dependencies in the Recycle Bin';
        if (capped) return missing ? 'Restore Warnings' : 'Storage Permissions Reduced';
        return binned ? 'Unavailable Dependencies' : 'Missing Dependencies';
    }

    protected get message(): string {
        const { capped, binned, missing } = this.kinds;
        const isPreview = this.data.context === 'preview';
        if (binned && !missing) {
            if (isPreview) return BINNED_PREVIEW_MESSAGE;
            return capped ? `${BINNED_MESSAGE} Also, ${CAPPED_CLAUSE}.` : BINNED_MESSAGE;
        }
        const reliesOn = `relies on dependencies that have since been deleted${binned ? ' or moved to the recycle bin' : ''}`;
        if (isPreview) {
            return `This version ${reliesOn}. Affected nodes are shown without ${binned ? 'the deleted ones' : 'them'}.`;
        }
        if (capped && !missing) return CAPPED_ONLY_MESSAGE;
        return `Flow restored successfully, but it ${reliesOn}${capped ? `, and ${CAPPED_CLAUSE}` : ''}. Affected nodes require adaptation.`;
    }

    protected isCapped(warning: RestoreWarning): boolean {
        return isCappedWarning(warning);
    }

    /** "Delete unticked — you don't have Files: Delete", naming the Classification Decision Table slot when it is one. */
    protected cappedText(warning: RestoreWarning): string {
        const grants = (warning.dropped_grants ?? []).map((grant) => GRANT_LABELS[grant]).join(', ');
        const missing = (warning.missing_permissions ?? []).join(', ');
        const slot = CODE_SLOT_LABELS[warning.field ?? ''];
        return `${grants} unticked${slot ? ` in ${slot} code` : ''} — you don't have ${missing}`;
    }

    private get kinds(): RestoreWarningKinds {
        return restoreWarningKinds(this.data.warnings);
    }

    public selectWarning(warning: RestoreWarningsDialogData['warnings'][number]): void {
        if (warning.node_id != null) {
            this.dialogRef.close(warning.node_id);
        }
    }
}
