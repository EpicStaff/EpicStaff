import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ReactiveFormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ButtonComponent,
    CustomInputComponent,
    ErrorBannerComponent,
    ExecutionTimeoutFieldComponent,
    HelpTooltipComponent,
    HintMessageComponent,
    JsonEditorComponent,
    SelectComponent,
    TextareaComponent,
    ToggleSwitchComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective, HasPermissionDirective } from '@shared/directives';
import { GetPythonCodeToolRequest } from '@shared/models';

import { NodeSecretsFieldComponent } from '../../../../visual-programming/components/node-secrets-field/node-secrets-field.component';
import { CodeEditorComponent } from '../code-editor/code-editor.component';
import { ParametersTableViewComponent } from './components/parameters-table-view/parameters-table-view.component';
import { CustomToolEditorBase } from './custom-tool-editor.base';

interface CreateCustomToolDialogData {
    selectedTool?: GetPythonCodeToolRequest;
}

@Component({
    selector: 'app-create-custom-tool-dialog',
    imports: [
        ReactiveFormsModule,
        MatTooltipModule,
        AppSvgIconComponent,
        ButtonComponent,
        CustomInputComponent,
        ErrorBannerComponent,
        ExecutionTimeoutFieldComponent,
        HelpTooltipComponent,
        HintMessageComponent,
        CodeEditorComponent,
        JsonEditorComponent,
        TextareaComponent,
        ToggleSwitchComponent,
        SelectComponent,
        ParametersTableViewComponent,
        EnterSubmitDirective,
        HasPermissionDirective,
        NodeSecretsFieldComponent,
        ValidationErrorsComponent,
    ],
    templateUrl: './create-custom-tool-dialog.component.html',
    styleUrls: ['./create-custom-tool-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CreateCustomToolDialogComponent extends CustomToolEditorBase {
    public readonly dialogTitle = computed(() => {
        if (this.isBuiltIn()) {
            return 'Built-in Tool';
        }
        return this.isEditMode() ? 'Edit Custom Tool' : 'Create Custom Tool';
    });

    private readonly dialogRef = inject<DialogRef<GetPythonCodeToolRequest>>(DialogRef);

    constructor() {
        super();

        this.dialogRef.disableClose = true;
        this.dialogRef.backdropClick.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => this.requestClose());
        this.dialogRef.keydownEvents.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((event) => {
            // A dropdown or a Monaco widget (suggestions, find) that closed on this Escape has taken it.
            if (event.key === 'Escape' && !event.defaultPrevented) {
                event.preventDefault();
                this.requestClose();
            }
        });
    }

    public close(): void {
        this.requestClose();
    }

    protected initialTool(): GetPythonCodeToolRequest | null {
        return inject<CreateCustomToolDialogData | null>(DIALOG_DATA, { optional: true })?.selectedTool ?? null;
    }

    protected afterSaved(result: GetPythonCodeToolRequest): void {
        this.dialogRef.close(result);
    }

    private requestClose(): void {
        if (this.isSaving()) {
            return;
        }
        if (!this.isDirty()) {
            this.dialogRef.close();
            return;
        }

        this.confirmDialog
            .confirm({
                title: 'Leave without saving?',
                message: 'You have unsaved changes in this tool.',
                cautionTitle: 'Attention',
                caution: 'If you leave now, your <strong>changes will be lost</strong>.',
                confirmText: 'Leave',
                cancelText: 'Cancel',
                type: 'warning',
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result === true) {
                    this.dialogRef.close();
                }
            });
    }
}
