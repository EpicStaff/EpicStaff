import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    inject,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormBuilder, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { EnterSubmitDirective } from '@shared/directives';
import { WebhookTriggerModel } from '@shared/models';
import { extractHttpErrorMessage, isClientError, showTelegramRegistrationWarning } from '@shared/utils';

import { wasHandledByForbiddenInterceptor } from '../../../core/interceptors/forbidden-interceptor-handled.util';
import { ToastService } from '../../../services/notifications';
import { WebhookTriggerService } from '../../services/webhook-trigger/webhook-trigger.service';
import { ButtonComponent, IconButtonComponent } from '../buttons';
import { ErrorBannerComponent } from '../error-banner/error-banner.component';
import { Issue, IssuesPanelComponent } from '../issues-panel';
import { WebhookTriggerFieldComponent } from '../webhook-trigger-field/webhook-trigger-field.component';

/** The id of the dialog's heading, which names the dialog (`ariaLabelledBy`). Only one such dialog is open at a time. */
export const WEBHOOK_TRIGGER_DIALOG_TITLE_ID = 'webhook-trigger-dialog-title';

export interface WebhookTriggerDialogData {
    trigger: WebhookTriggerModel | null;
}

@Component({
    selector: 'app-webhook-trigger-dialog',
    templateUrl: './webhook-trigger-dialog.component.html',
    styleUrls: ['./webhook-trigger-dialog.component.scss'],
    imports: [
        ReactiveFormsModule,
        ButtonComponent,
        IconButtonComponent,
        ErrorBannerComponent,
        IssuesPanelComponent,
        WebhookTriggerFieldComponent,
        EnterSubmitDirective,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class WebhookTriggerDialogComponent implements OnInit {
    private readonly triggerField = viewChild.required(WebhookTriggerFieldComponent);

    private fb = inject(FormBuilder);
    private dialogRef = inject(DialogRef<WebhookTriggerModel | null>);
    private service = inject(WebhookTriggerService);
    private toastService = inject(ToastService);
    private destroyRef = inject(DestroyRef);
    private readonly field = viewChild(WebhookTriggerFieldComponent);

    data: WebhookTriggerDialogData = inject(DIALOG_DATA);

    protected readonly titleId = WEBHOOK_TRIGGER_DIALOG_TITLE_ID;

    isSubmitting = signal(false);
    errorMessage = signal<string | null>(null);

    protected readonly issues = computed<Issue[]>(() => this.field()?.issues() ?? []);
    protected readonly isIssuesPanelOpen = signal(false);

    form!: FormGroup;

    ngOnInit(): void {
        this.form = this.fb.group({
            webhook_trigger: [this.data.trigger ?? null],
        });
    }

    get isEdit(): boolean {
        return !!this.data.trigger?.id;
    }

    onSubmit(): void {
        if (this.form.invalid) {
            this.form.markAllAsTouched();
            return;
        }
        // Built by the field, not taken from the form control: an untouched control still holds the trigger as loaded,
        // and saving that would send its loaded state back, undoing a switch made since it was loaded.
        const trigger = this.triggerField().currentValue();
        if (trigger == null || typeof trigger === 'number') {
            return;
        }

        this.isSubmitting.set(true);
        this.errorMessage.set(null);

        const request$ = trigger.id ? this.service.update(trigger.id, trigger) : this.service.create(trigger);

        request$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: (saved) => {
                showTelegramRegistrationWarning(this.toastService, saved);
                this.dialogRef.close(saved);
            },
            error: (err: HttpErrorResponse) => {
                this.isSubmitting.set(false);
                // Already told in a toast, e.g. the flows lacking Run that the save would affect.
                if (wasHandledByForbiddenInterceptor(err)) return;
                const fallback = 'Failed to save webhook trigger.';
                this.errorMessage.set(isClientError(err) ? extractHttpErrorMessage(err, fallback) : fallback);
            },
        });
    }

    onCancel(): void {
        this.dialogRef.close(null);
    }

    protected toggleIssuesPanel(): void {
        this.isIssuesPanelOpen.update((open) => !open);
    }

    protected closeIssuesPanel(): void {
        this.isIssuesPanelOpen.set(false);
    }

    protected onScrollToIssue(issue: Issue): void {
        this.field()?.scrollToIssue(issue);
    }
}
