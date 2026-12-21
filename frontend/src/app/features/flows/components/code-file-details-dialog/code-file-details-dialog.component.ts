import { DIALOG_DATA } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { CopyFieldComponent, DialogShellComponent } from '@shared/components';

export interface CodeFileDetailsDialogData {
    entrypoint: string;
    libraries: string[];
}

@Component({
    selector: 'app-code-file-details-dialog',
    imports: [CopyFieldComponent, DialogShellComponent],
    templateUrl: './code-file-details-dialog.component.html',
    styleUrls: ['./code-file-details-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CodeFileDetailsDialogComponent {
    readonly data = inject<CodeFileDetailsDialogData>(DIALOG_DATA);

    get entrypointSignature(): string {
        return `def ${this.data.entrypoint}(...)`;
    }
}
