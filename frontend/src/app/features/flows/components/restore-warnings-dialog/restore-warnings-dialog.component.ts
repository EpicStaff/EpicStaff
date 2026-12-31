import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, Inject } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, DialogShellComponent } from '@shared/components';

import { RestoreWarning } from '../../models/graph.model';

export interface RestoreWarningsDialogData {
    warnings: RestoreWarning[];
    /** Where the warnings come from: an actual restore (default) or a read-only version preview. */
    context?: 'restore' | 'preview';
}

const RESTORE_MESSAGE =
    'Flow restored successfully, but it relies on dependencies that have since been deleted. Affected nodes require adaptation.';
const FILE_ACCESS_ONLY_MESSAGE = 'Flow restored successfully, but some file access in its flow files was dropped.';
const MIXED_MESSAGE =
    'Flow restored successfully, but it relies on dependencies that have since been deleted, and some file access in its flow files was dropped. Affected nodes require adaptation.';
const PREVIEW_MESSAGE =
    'This version relies on dependencies that have since been deleted. Affected nodes are shown without them.';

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
        if (this.fileAccessOnly) return 'File Access Reduced';
        return this.hasFileAccessDropped ? 'Restore Warnings' : 'Missing Dependencies';
    }

    protected get message(): string {
        if (this.data.context === 'preview') return PREVIEW_MESSAGE;
        if (this.fileAccessOnly) return FILE_ACCESS_ONLY_MESSAGE;
        return this.hasFileAccessDropped ? MIXED_MESSAGE : RESTORE_MESSAGE;
    }

    /** A file action the flow's Flow files lost: its `message` says it all, and it names no node to open. */
    protected isFileAccessDropped(warning: RestoreWarning): boolean {
        return warning.type === 'file_access_dropped';
    }

    private get hasFileAccessDropped(): boolean {
        return this.data.warnings.some((warning) => this.isFileAccessDropped(warning));
    }

    private get fileAccessOnly(): boolean {
        return (
            this.data.warnings.length > 0 && this.data.warnings.every((warning) => this.isFileAccessDropped(warning))
        );
    }

    public selectWarning(warning: RestoreWarningsDialogData['warnings'][number]): void {
        if (warning.node_id != null) {
            this.dialogRef.close(warning.node_id);
        }
    }
}
