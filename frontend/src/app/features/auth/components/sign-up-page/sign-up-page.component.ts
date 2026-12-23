import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import {
    AppSvgIconComponent,
    ButtonComponent,
    CheckboxComponent,
    CustomInputComponent,
    PasswordStrengthComponent,
    Spinner2Component,
    ValidationErrorsComponent,
} from '@shared/components';
import { ServerErrorsDirective, ServerErrorsRef } from '@shared/directives';
import { newAccountEmailValidator, notNumericOnlyValidator } from '@shared/form-validators';
import { HttpStatus } from '@shared/models';
import { extractFieldErrors, extractServerMessage } from '@shared/utils';
import { forkJoin, timer } from 'rxjs';

import { AuthService } from '../../../../services/auth/auth.service';
import { ToastService } from '../../../../services/notifications';

type PageState = 'form' | 'loading' | 'success';

@Component({
    selector: 'app-sign-up',
    imports: [
        RouterLink,
        ReactiveFormsModule,
        ButtonComponent,
        CustomInputComponent,
        PasswordStrengthComponent,
        ValidationErrorsComponent,
        CheckboxComponent,
        AppSvgIconComponent,
        ServerErrorsDirective,
        Spinner2Component,
    ],
    templateUrl: './sign-up-page.component.html',
    styleUrls: ['./sign-up-page.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SignUpPageComponent {
    private readonly authService = inject(AuthService);
    private readonly router = inject(Router);
    private readonly toast = inject(ToastService);

    readonly serverErrorsRef = new ServerErrorsRef();

    readonly termsControl = new FormControl(false);

    readonly form = new FormGroup({
        email: new FormControl('', {
            nonNullable: true,
            validators: [Validators.required, newAccountEmailValidator()],
        }),
        password: new FormControl('', {
            nonNullable: true,
            validators: [
                Validators.required,
                Validators.minLength(8),
                Validators.maxLength(40),
                notNumericOnlyValidator(),
            ],
        }),
    });

    readonly state = signal<PageState>('form');

    get password(): string {
        return this.form.get('password')!.value;
    }

    onSubmit(): void {
        this.serverErrorsRef.clear();
        this.form.markAllAsTouched();
        if (this.form.invalid || !this.termsControl.value || this.state() !== 'form') return;

        this.state.set('loading');

        const { email, password } = this.form.getRawValue();

        forkJoin([this.authService.runSetup({ email, password }), timer(1000)]).subscribe({
            next: ([resp]) => {
                this.authService.storeAccessToken(resp.access);
                this.state.set('success');
                timer(1000).subscribe(() => {
                    void this.router.navigate(['/onboarding']);
                });
            },
            error: (err: HttpErrorResponse) => {
                this.state.set('form');
                const fieldErrors = extractFieldErrors(err);
                if (fieldErrors.length) {
                    this.serverErrorsRef.setErrors(fieldErrors);
                    return;
                }
                if (err.status === HttpStatus.Conflict) {
                    this.toast.error(extractServerMessage(err) ?? 'Conflict');
                    return;
                }
                this.toast.error('Something went wrong. Please try again.');
            },
        });
    }
}
