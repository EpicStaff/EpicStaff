import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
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

import { CreateCustomToolTourActions } from '../../../../features/create-tool-tour/create-tool-tour-actions.service';
import { CREATE_TOOL_TOUR_ANCHORS } from '../../../../features/create-tool-tour/create-tool-tour-anchors';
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

    protected readonly tourAnchors = CREATE_TOOL_TOUR_ANCHORS;

    private readonly dialogRef = inject<DialogRef<GetPythonCodeToolRequest>>(DialogRef);
    private readonly tourActions = inject(CreateCustomToolTourActions);

    constructor() {
        super();

        // Register tour hooks. The facade only reads these when the Create Tool tour is active, so it is safe
        // to always register. One teardown reverses the whole bundle when this component is destroyed.
        const userInputRowCount = computed(
            () => this.tableVariables().filter((v) => v.input_type === 'user_input').length
        );
        const firstUserInputRowName = computed<string | null>(() => {
            const first = this.tableVariables().find((v) => v.input_type === 'user_input');
            return first ? first.name : null;
        });
        const firstUserInputRowChildren = computed(() => {
            const first = this.tableVariables().find((v) => v.input_type === 'user_input');
            return Array.isArray(first?.children) ? first.children : [];
        });
        const firstChildUserInputRowCount = computed(() => firstUserInputRowChildren().length);
        const firstChildUserInputRowName = computed<string | null>(() => {
            const first = firstUserInputRowChildren()[0];
            return first ? (first.name ?? null) : null;
        });
        const firstChildUserInputRowDefaultValue = computed<string | null>(() => {
            const first = firstUserInputRowChildren()[0];
            if (!first) return null;
            const raw = first.default_value;
            return raw == null ? null : String(raw);
        });
        const nameValue = toSignal(this.form.controls.name.valueChanges, {
            initialValue: this.form.controls.name.value,
        });
        // The name control carries an async uniqueness check; while it is PENDING or the control is INVALID the tour
        // must not let `name` advance. Reflect that by hiding the value from `hasName` until the control settles to
        // VALID — the tour's Next gate then stays disabled on an in-flight or failed check, matching the inline error.
        const nameStatus = toSignal(this.form.controls.name.statusChanges, {
            initialValue: this.form.controls.name.status,
        });
        const nameValueWhenValid = computed<string | null>(() =>
            nameStatus() === 'VALID' ? (nameValue() ?? null) : null
        );
        const descriptionValue = toSignal(this.form.controls.description.valueChanges, {
            initialValue: this.form.controls.description.value,
        });
        const teardownTourHandles = this.tourActions.register({
            dialogCloser: () => this.dialogRef.close(),
            userInputRowCount,
            firstUserInputRowName,
            firstChildUserInputRowCount,
            firstChildUserInputRowName,
            firstChildUserInputRowDefaultValue,
            nameValue: nameValueWhenValid,
            descriptionValue,
            parametersTableModeSetter: (on) => this.setParametersTableMode(on),
        });
        this.destroyRef.onDestroy(teardownTourHandles);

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
