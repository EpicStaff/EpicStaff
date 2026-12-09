import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, Inject, inject, OnDestroy, OnInit, ViewChild } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ButtonComponent,
    LabelDropdownComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective, ServerErrorsDirective, ServerErrorsRef } from '@shared/directives';
import { of, Subscription } from 'rxjs';
import { finalize, map, switchMap } from 'rxjs/operators';

import { CreateFlowTourActions } from '../../../create-flow-tour/create-flow-tour-actions.service';
import { CREATE_FLOW_TOUR_ANCHORS } from '../../../create-flow-tour/create-flow-tour-anchors';
import { CreateGraphDtoRequest, GraphDto } from '../../models/graph.model';
import { FlowsStorageService } from '../../services/flows-storage.service';

export interface FlowDialogData {
    isEdit: boolean;
    flow?: GraphDto;
}

@Component({
    selector: 'app-create-flow-dialog',
    imports: [
        ReactiveFormsModule,
        MatTooltipModule,
        ButtonComponent,
        AppSvgIconComponent,
        LabelDropdownComponent,
        ValidationErrorsComponent,
        ServerErrorsDirective,
        EnterSubmitDirective,
    ],
    templateUrl: './create-flow-dialog.component.html',
    changeDetection: ChangeDetectionStrategy.Eager,
    styleUrls: ['./create-flow-dialog.component.scss'],
})
export class CreateFlowDialogComponent implements OnInit, OnDestroy {
    flowForm: FormGroup;
    isEditMode = false;
    dialogTitle = 'Create New Flow';
    submitButtonText = 'Create';
    originalFlow?: GraphDto;
    public selectedIcon: string | null = null;
    public isSubmitting = false;
    public readonly nameErrorsRef = new ServerErrorsRef();
    protected readonly CREATE_FLOW_TOUR_ANCHORS = CREATE_FLOW_TOUR_ANCHORS;

    private flowsStorageService = inject(FlowsStorageService);
    private tourActions = inject(CreateFlowTourActions);

    @ViewChild(LabelDropdownComponent)
    private labelDropdown?: LabelDropdownComponent;
    private keydownSubscription?: Subscription;
    private unregisterTourDialog?: () => void;
    private unregisterTourNameValue?: () => void;

    constructor(
        public dialogRef: DialogRef<GraphDto | undefined>,
        @Inject(DIALOG_DATA) public data: FlowDialogData
    ) {
        this.unregisterTourDialog = this.tourActions.registerCreateFlowDialog(
            () => this.dialogRef.close(),
            () => this.onSubmit()
        );
        this.flowForm = new FormGroup({
            name: new FormControl('', [Validators.required]),
            description: new FormControl(''),
            flow_icon: new FormControl(''),
            label_ids: new FormControl<number[]>([]),
        });

        const nameValue = toSignal(this.flowForm.controls['name'].valueChanges, {
            initialValue: this.flowForm.controls['name'].value as string,
        });
        this.unregisterTourNameValue = this.tourActions.registerFlowNameValue(nameValue);

        if (data && data.isEdit && data.flow) {
            this.isEditMode = true;
            this.dialogTitle = 'Edit Flow';
            this.submitButtonText = 'Save';
            this.originalFlow = data.flow;
        }
    }

    ngOnInit(): void {
        if (this.isEditMode && this.data.flow) {
            this.flowForm.patchValue({
                name: this.data.flow.name,
                description: this.data.flow.description || '',
                flow_icon:
                    ((this.data.flow.metadata as unknown as Record<string, unknown>)?.['flow_icon'] as string) || '',
                label_ids: this.data.flow.label_ids || [],
            });
            this.selectedIcon =
                ((this.data.flow.metadata as unknown as Record<string, unknown>)?.['flow_icon'] as string) || null;
        }

        this.keydownSubscription = this.dialogRef.keydownEvents.subscribe((event: KeyboardEvent) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                if (this.labelDropdown?.isOpen()) {
                    return;
                }
                event.preventDefault();
                event.stopPropagation();
                this.onSubmit();
            }
        });
    }

    ngOnDestroy(): void {
        this.keydownSubscription?.unsubscribe();
        this.unregisterTourDialog?.();
        this.unregisterTourNameValue?.();
    }

    onSubmit(): void {
        if (this.flowForm.invalid || this.isSubmitting) {
            this.flowForm.markAllAsTouched();
            return;
        }

        this.nameErrorsRef.clear();

        const trimmedName = (this.flowForm.value.name as string).trim();
        this.flowForm.get('name')?.setValue(trimmedName, { emitEvent: false });
        const formValue = this.flowForm.value;

        const isDuplicate = this.flowsStorageService
            .flows()
            .some((f) => f.name.toLowerCase() === trimmedName.toLowerCase() && f.id !== this.originalFlow?.id);
        if (isDuplicate) {
            this.nameErrorsRef.setErrors([
                {
                    field: 'name',
                    value: trimmedName,
                    reason: 'A flow with this name already exists. Please choose a different name.',
                },
            ]);
            return;
        }

        this.isSubmitting = true;

        if (this.isEditMode && this.originalFlow) {
            this.flowsStorageService
                .patchUpdateFlow(
                    this.originalFlow.id,
                    {
                        name: formValue.name,
                        description: formValue.description || '',
                        label_ids: formValue.label_ids || [],
                    },
                    this.originalFlow.save_version
                )
                .pipe(finalize(() => (this.isSubmitting = false)))
                .subscribe({
                    next: (updatedFlow) => this.dialogRef.close(updatedFlow),
                    error: (err: HttpErrorResponse) => this.setNameError(err, trimmedName, 'update'),
                });
            return;
        }

        // Default metadata for a new flow
        const newFlowMetadata: Record<string, unknown> = {
            flow_icon: formValue.flow_icon || undefined,
            nodes: [],
            connections: [],
            groups: [],
        };

        const requestData: CreateGraphDtoRequest = {
            name: formValue.name,
            description: formValue.description || undefined,
            metadata: newFlowMetadata,
        };

        this.flowsStorageService
            .createFlow(requestData)
            .pipe(
                switchMap((newFlow) => {
                    const labelIds: number[] = formValue.label_ids || [];
                    if (labelIds.length === 0) return of(newFlow);
                    return this.flowsStorageService
                        .updateFlowLabels(newFlow.id, labelIds, newFlow.save_version)
                        .pipe(map(() => newFlow));
                }),
                finalize(() => (this.isSubmitting = false))
            )
            .subscribe({
                next: (newFlow: GraphDto) => {
                    this.tourActions.notifyCreateFlowSubmitting();
                    this.dialogRef.close(newFlow);
                },
                error: (err: HttpErrorResponse) => this.setNameError(err, trimmedName, 'create'),
            });
    }

    onCancel(): void {
        this.dialogRef.close();
    }

    onIconSelected(icon: string | null): void {
        this.selectedIcon = icon;
        this.flowForm.get('flow_icon')?.setValue(icon || '');
    }

    private setNameError(err: HttpErrorResponse, name: string, action: 'create' | 'update'): void {
        const nameError = err?.error?.name?.[0] as string | undefined;
        const reason = nameError?.toLowerCase().includes('already exists')
            ? 'A flow with this name already exists. Please choose a different name.'
            : action === 'create'
              ? 'Failed to create flow. Please try again.'
              : 'Failed to update flow. Please try again.';
        this.nameErrorsRef.setErrors([{ field: 'name', value: name, reason }]);
    }
}
