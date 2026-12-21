import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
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
import {
    ButtonComponent,
    ErrorBannerComponent,
    IconButtonComponent,
    Issue,
    IssuesPanelComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';

import {
    RealtimeConfig,
    RealtimeConfigFormComponent,
    RealtimeProvider,
} from '../realtime-config-form/realtime-config-form.component';

/** Edits `config`, its provider fixed; a null `config` creates one, starting at `provider`. */
export interface RealtimeConfigDialogData {
    provider: RealtimeProvider;
    config: RealtimeConfig | null;
}

/** The Voice dialog has a fixed height, unlike the model config dialog, which sizes itself; open it with this size. */
export const VOICE_DIALOG_SIZE = { height: '800px', maxHeight: '90vh', width: '560px' };

@Component({
    selector: 'app-realtime-config-dialog',
    templateUrl: './realtime-config-dialog.component.html',
    styleUrls: ['./realtime-config-dialog.component.scss'],
    imports: [
        ButtonComponent,
        ErrorBannerComponent,
        IconButtonComponent,
        IssuesPanelComponent,
        EnterSubmitDirective,
        RealtimeConfigFormComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RealtimeConfigDialogComponent implements OnInit {
    private readonly form = viewChild(RealtimeConfigFormComponent);

    protected readonly isSaving = computed(() => this.form()?.isSubmitting() ?? false);
    protected readonly saveError = computed(() => this.form()?.errorMessage() ?? null);
    protected readonly issues = computed<Issue[]>(() => this.form()?.issues() ?? []);
    protected readonly isIssuesPanelOpen = signal(false);

    protected readonly data = inject<RealtimeConfigDialogData>(DIALOG_DATA);
    protected readonly title = `${this.data.config ? 'Edit' : 'Create'} Voice Configuration`;
    protected readonly saveLabel = computed(() => {
        if (this.isSaving()) return 'Saving…';
        return this.data.config ? 'Save changes' : 'Create configuration';
    });

    private readonly dialogRef = inject(DialogRef);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        this.dialogRef.keydownEvents.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((event: KeyboardEvent) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                event.preventDefault();
                this.onSave();
            }
            // disableClose keeps a stray backdrop click from losing the form; Escape is asked for, so it cancels.
            // A dropdown that closed on this Escape has taken it.
            if (event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented) {
                event.preventDefault();
                this.onCancel();
            }
        });
    }

    onSave(): void {
        this.form()?.submit();
    }

    onSaved(): void {
        this.dialogRef.close(true);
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
        this.form()?.scrollToIssue(issue);
    }
}
