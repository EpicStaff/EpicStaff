import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
    AbstractControl,
    FormBuilder,
    FormGroup,
    ReactiveFormsModule,
    ValidationErrors,
    Validators,
} from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ButtonComponent,
    CustomInputComponent,
    TextareaComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { notWhitespaceValidator } from '@shared/form-validators';
import { Secret } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import {
    extractFieldErrorMessages,
    extractHttpErrorMessage,
    isAllowedSecretName,
    joinErrorMessages,
} from '@shared/utils';

import { wasHandledByForbiddenInterceptor } from '../../../../core/interceptors/forbidden-interceptor-handled.util';

// The shared secret-name rule, identical to the server's: the name is inserted into Python code, also inside strings.
// An error of its own rather than `Validators.pattern`, whose message does not say which characters a name may use.
function secretNameValidator(control: AbstractControl): ValidationErrors | null {
    const value: unknown = control.value;
    if (typeof value !== 'string' || value === '') return null;
    return isAllowedSecretName(value) ? null : { secretName: true };
}

export interface AddSecretDialogData {
    secret: Pick<Secret, 'id' | 'name'>;
}

@Component({
    selector: 'app-add-secret-dialog',
    templateUrl: './add-secret-dialog.component.html',
    styleUrls: ['./add-secret-dialog.component.scss'],
    imports: [
        ReactiveFormsModule,
        CustomInputComponent,
        TextareaComponent,
        ButtonComponent,
        ValidationErrorsComponent,
        AppSvgIconComponent,
        MatTooltipModule,
        EnterSubmitDirective,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AddSecretDialogComponent {
    private readonly fb = inject(FormBuilder);
    private readonly dialogRef = inject(DialogRef<Secret | null>);
    private readonly secretsStorageService = inject(SecretsStorageService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly secretToChange = inject<AddSecretDialogData | null>(DIALOG_DATA, { optional: true })?.secret;

    protected readonly isChangeMode = this.secretToChange !== undefined;
    protected readonly title = this.isChangeMode ? 'Change value' : 'Create Secret';
    protected readonly valuePlaceholder = this.isChangeMode ? 'Paste the new value' : 'Paste the secret value';

    public readonly form: FormGroup = this.fb.group({
        // Checked here as well as on the server so the error shows before the request instead of after it.
        name: this.secretToChange
            ? [{ value: this.secretToChange.name, disabled: true }]
            : ['', [Validators.required, notWhitespaceValidator(), secretNameValidator]],
        value: ['', Validators.required],
    });

    public readonly isSubmitting = signal<boolean>(false);
    public readonly errorMessage = signal<string | null>(null);
    protected readonly submitLabel = computed(() => {
        if (this.isChangeMode) return this.isSubmitting() ? 'Saving...' : 'Save';
        return this.isSubmitting() ? 'Creating...' : 'Create secret';
    });

    public onCancel(): void {
        if (this.isSubmitting()) return;
        this.dialogRef.close(null);
    }

    public onSubmit(): void {
        if (this.form.invalid) {
            this.form.markAllAsTouched();
            return;
        }

        const disableCloseBeforeSubmit = this.dialogRef.disableClose;
        this.dialogRef.disableClose = true;
        this.isSubmitting.set(true);
        this.errorMessage.set(null);

        const request$ = this.secretToChange
            ? this.secretsStorageService.updateSecretValue(
                  this.secretToChange.id,
                  this.form.controls['value'].value as string
              )
            : this.secretsStorageService.createSecret(this.form.value);

        request$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: (secret) => {
                this.isSubmitting.set(false);
                this.dialogRef.close(secret);
            },
            error: (err: HttpErrorResponse) => {
                this.dialogRef.disableClose = disableCloseBeforeSubmit;
                this.isSubmitting.set(false);
                // Already told in a toast, e.g. a secret whose value the user may not change.
                if (wasHandledByForbiddenInterceptor(err)) return;
                // The value is the only field the server can refuse, so its reason is shown without the field name.
                const valueReasons = extractFieldErrorMessages(err, 'value');
                this.errorMessage.set(
                    valueReasons.length ? joinErrorMessages(valueReasons) : extractHttpErrorMessage(err)
                );
            },
        });
    }
}
