import { DIALOG_DATA, DialogModule, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, inject, OnInit } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ReactiveFormsModule } from '@angular/forms';
import {
    AppSvgIconComponent,
    BinnedSecretNoteComponent,
    ButtonComponent,
    CustomInputComponent,
    DialogShellComponent,
    HintMessageComponent,
    InputNumberComponent,
    SelectComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective, HasEntityActionDirective, HasPermissionDirective } from '@shared/directives';
import { GetMcpToolRequest } from '@shared/models';

import { McpToolEditorBase } from './mcp-tool-editor.base';

interface DialogData {
    selectedTool?: GetMcpToolRequest;
}

@Component({
    selector: 'app-mcp-tool-dialog',
    imports: [
        BinnedSecretNoteComponent,
        ReactiveFormsModule,
        DialogModule,
        AppSvgIconComponent,
        ButtonComponent,
        CustomInputComponent,
        DialogShellComponent,
        EnterSubmitDirective,
        HasEntityActionDirective,
        HasPermissionDirective,
        HintMessageComponent,
        InputNumberComponent,
        SelectComponent,
        ValidationErrorsComponent,
    ],
    templateUrl: './mcp-tool-dialog.component.html',
    styleUrls: ['./mcp-tool-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class McpToolDialogComponent extends McpToolEditorBase implements OnInit {
    public readonly data = inject<DialogData>(DIALOG_DATA);
    private readonly dialogRef = inject<DialogRef<GetMcpToolRequest>>(DialogRef);

    override ngOnInit(): void {
        super.ngOnInit();
        this.dialogRef.keydownEvents.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((event: KeyboardEvent) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                if (this.form.status === 'PENDING') return;
                event.preventDefault();
                this.onSave();
            }
        });
    }

    public onCancel(): void {
        this.dialogRef.close(undefined);
    }

    protected initialTool(): GetMcpToolRequest | null {
        return inject<DialogData | null>(DIALOG_DATA)?.selectedTool ?? null;
    }

    protected afterSaved(tool: GetMcpToolRequest): void {
        this.dialogRef.close(tool);
    }
}
