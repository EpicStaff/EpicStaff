import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    inject,
    OnDestroy,
    OnInit,
    signal,
    ViewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { ButtonComponent, LabelDropdownComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { extractFieldErrorMessages } from '@shared/utils';
import { Subscription } from 'rxjs';
import { finalize } from 'rxjs/operators';

import { FlowsStorageService } from '../../services/flows-storage.service';

const DUPLICATE_NAME_MESSAGE = 'A flow with this name already exists. Please choose a different name.';

interface FlowRenameData {
    flowName: string;
    title?: string;
    flow?: { id: number; name: string; description: string; label_ids?: number[]; save_version?: number };
}

@Component({
    selector: 'app-flow-rename-dialog',
    imports: [FormsModule, ButtonComponent, LabelDropdownComponent, EnterSubmitDirective, MatTooltip],
    changeDetection: ChangeDetectionStrategy.OnPush,
    template: `
        <div
            class="dialog-container"
            data-test="flow-rename-dialog"
            (appEnterSubmit)="save()"
            [appEnterSubmitDisabled]="isSubmitting || !newName || !newName.trim().length"
        >
            <h2 class="dialog-title">{{ data.title || 'Edit Flow' }}</h2>
            <div class="dialog-content">
                <div class="form-group">
                    <label for="flowName">Flow Name</label>
                    <input
                        type="text"
                        id="flowName"
                        data-test="flow-rename-name-input"
                        matTooltip="Flow Name"
                        class="form-control"
                        [(ngModel)]="newName"
                        (ngModelChange)="clearNameError()"
                        [attr.aria-invalid]="nameError ? true : null"
                        [attr.aria-describedby]="nameError ? 'flowNameError' : null"
                        required
                        placeholder="Enter flow name"
                        autocomplete="off"
                    />
                    @if (nameError) {
                        <div
                            id="flowNameError"
                            class="field-error"
                            data-test="flow-rename-name-error"
                        >
                            {{ nameError }}
                        </div>
                    }
                </div>
                @if (data.flow) {
                    <div class="form-group">
                        <label>Labels</label>
                        <app-label-dropdown
                            [selectedLabelIds]="selectedLabelIds"
                            (selectionChange)="selectedLabelIds = $event"
                        ></app-label-dropdown>
                    </div>
                    <div class="form-group">
                        <label for="flowDescription">Description</label>
                        <textarea
                            id="flowDescription"
                            matTooltip="Description"
                            class="form-control"
                            [(ngModel)]="description"
                            placeholder="Enter flow description (optional)"
                            rows="3"
                        ></textarea>
                    </div>
                }
            </div>
            @if (errorMessage) {
                <div class="error-message-block">{{ errorMessage }}</div>
            }
            <div class="dialog-actions">
                <app-button
                    type="ghost"
                    (click)="cancel()"
                    [disabled]="isSubmitting"
                    >Cancel</app-button
                >
                <app-button
                    type="primary"
                    data-test="flow-rename-save-button"
                    [disabled]="isSubmitting || !newName || !newName.trim().length"
                    (click)="save()"
                    >Save</app-button
                >
            </div>
        </div>
    `,
    styles: [
        `
            @use '../../../../../styles/validation-message';

            .dialog-container {
                background: var(--color-sidenav-background);
                border-radius: 12px;
                padding: 1.5rem;
                width: 500px;
                max-width: 100%;
            }

            .dialog-title {
                margin-top: 0;
                margin-bottom: 1.5rem;
                color: var(--color-text-primary);
                font-size: var(--text-h3-size);
                font-weight: var(--text-h3-weight);
            }

            .dialog-content {
                margin-bottom: 1.5rem;
            }

            .form-group {
                margin-bottom: 1rem;
            }

            label {
                display: block;
                margin-bottom: 0.5rem;
                color: var(--color-text-secondary);
                font-size: 0.875rem;
            }

            .form-control {
                width: 100%;
                padding: 0.625rem;
                background-color: var(--color-input-background);
                border: 1px solid var(--color-input-border);
                border-radius: var(--radius-lg);
                color: var(--color-text-primary);
                font-size: 0.875rem;
                transition: border-color 0.2s;
                resize: vertical;
                box-sizing: border-box;
            }

            input.form-control {
                height: var(--control-height-md);
                padding-block: 0;
            }

            .form-control:focus {
                outline: none;
                border-color: var(--accent-color);
            }

            .dialog-actions {
                display: flex;
                justify-content: flex-end;
                gap: 0.75rem;
            }

            .field-error {
                @include validation-message.item;
                margin-top: 0.5rem;
            }

            .error-message-block {
                padding: 0.5rem 0.75rem;
                color: var(--color-error);
                font-size: 0.75rem;
                margin-top: 4px;
            }
        `,
    ],
})
export class FlowRenameDialogComponent implements OnInit, OnDestroy {
    private readonly dialogRef = inject(DialogRef);
    private readonly cdr = inject(ChangeDetectorRef);
    public readonly data = inject<FlowRenameData>(DIALOG_DATA);
    private readonly flowsStorage = inject(FlowsStorageService);

    public newName = this.data.flowName;
    public description = '';
    public selectedLabelIds: number[] = [];
    public nameError = '';
    public errorMessage = '';
    public isSubmitting = false;

    public isValid = signal<boolean>(true);

    @ViewChild(LabelDropdownComponent)
    private labelDropdown?: LabelDropdownComponent;
    private keydownSubscription?: Subscription;

    ngOnInit(): void {
        if (this.data.flow) {
            this.description = this.data.flow.description || '';
            this.selectedLabelIds = [...(this.data.flow.label_ids || [])];
        }
        this.validateName();
        this.keydownSubscription = this.dialogRef.keydownEvents.subscribe((event: KeyboardEvent) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                if (this.labelDropdown?.isOpen()) {
                    return;
                }

                event.preventDefault();
                event.stopPropagation();
                this.save();
            }
        });
    }

    ngOnDestroy(): void {
        this.keydownSubscription?.unsubscribe();
    }

    private validateName(): void {
        this.isValid.set(!!this.newName && this.newName.trim().length > 0);
    }

    public save(): void {
        if (this.isSubmitting) {
            return;
        }
        this.validateName();
        if (!this.isValid()) return;

        if (this.data.flow) {
            const trimmedName = this.newName.trim();
            this.newName = trimmedName;
            const isDuplicate = this.flowsStorage
                .flows()
                .some((f) => f.name.toLowerCase() === trimmedName.toLowerCase() && f.id !== this.data.flow!.id);
            if (isDuplicate) {
                this.nameError = DUPLICATE_NAME_MESSAGE;
                this.cdr.markForCheck();
                return;
            }

            this.isSubmitting = true;
            this.nameError = '';
            this.errorMessage = '';
            this.cdr.markForCheck();

            this.flowsStorage
                .patchUpdateFlow(
                    this.data.flow.id,
                    { name: this.newName, description: this.description, label_ids: this.selectedLabelIds },
                    this.data.flow.save_version!
                )
                .pipe(
                    finalize(() => {
                        this.isSubmitting = false;
                        this.cdr.markForCheck();
                    })
                )
                .subscribe({
                    next: (updatedFlow) => this.dialogRef.close(updatedFlow),
                    error: (err: HttpErrorResponse) => {
                        this.showUpdateError(err);
                        this.cdr.markForCheck();
                    },
                });
        } else {
            this.dialogRef.close(this.newName);
        }
    }

    public clearNameError(): void {
        this.nameError = '';
    }

    public cancel(): void {
        this.dialogRef.close();
    }

    /** A refusal of the name goes under the name field; any other failure under the form. */
    private showUpdateError(err: HttpErrorResponse): void {
        const nameError = extractFieldErrorMessages(err, 'name')[0];
        if (nameError) {
            this.nameError = nameError.toLowerCase().includes('already exists') ? DUPLICATE_NAME_MESSAGE : nameError;
            return;
        }
        this.errorMessage = 'Failed to update flow. Please try again.';
    }
}
