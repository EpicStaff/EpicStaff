import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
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
    DialogShellComponent,
    ErrorBannerComponent,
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

@Component({
    selector: 'app-realtime-config-dialog',
    templateUrl: './realtime-config-dialog.component.html',
    styleUrls: ['./realtime-config-dialog.component.scss'],
    imports: [
        ButtonComponent,
        DialogShellComponent,
        ErrorBannerComponent,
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
        this.isIssuesPanelOpen.set(this.data.config?.needs_review ?? false);
        this.dialogRef.keydownEvents.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((event: KeyboardEvent) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                event.preventDefault();
                this.onSave();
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
