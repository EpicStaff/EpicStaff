import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import {
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    computed,
    DestroyRef,
    inject,
    OnInit,
    signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { AuthorshipDetailsSource, AuthorshipFooterComponent, DialogShellComponent } from '@shared/components';

import { GraphNoteModel } from '../../core/models/node.model';

export interface NoteEditDialogData {
    node: GraphNoteModel;
    /** Who created and who last edited the note; the dialog cannot read the editor's store itself. */
    authorship: AuthorshipDetailsSource;
    readonly?: boolean;
}

/** Closing saves: ✕, Esc and Ctrl+S all close with the note text (nothing in read-only mode). */
@Component({
    selector: 'app-note-edit-dialog',
    imports: [FormsModule, AuthorshipFooterComponent, DialogShellComponent],
    template: `
        <!-- The backdrop doesn't close it: a stray click next to the note keeps it open, as before. -->
        <app-dialog-shell
            data-test="note-edit-dialog"
            icon="note"
            size="large"
            bodyLayout="fill"
            [dialogTitle]="data.readonly ? 'View Note' : 'Edit Note'"
            [closeOnBackdrop]="false"
            [closeResult]="closeResult()"
        >
            <div class="note">
                <textarea
                    class="note-textarea"
                    data-test="note-edit-text-input"
                    [(ngModel)]="noteContent"
                    placeholder="Add note text..."
                    aria-label="Note text"
                    [readonly]="data.readonly"
                    autofocus
                ></textarea>
            </div>

            <app-authorship-footer
                class="authorship"
                [createdBy]="data.authorship.created_by"
                [createdAt]="data.authorship.created_at"
                [lastEditedBy]="data.authorship.last_edited_by"
                [lastEditedAt]="data.authorship.last_edited_at"
            />
        </app-dialog-shell>
    `,
    styles: [
        `
            app-dialog-shell {
                --dialog-shell-icon-color: var(--accent-color);
            }

            .note {
                flex: 1;
                display: flex;
                flex-direction: column;
                min-height: 0;
                padding: var(--space-2xl) var(--space-4xl);
            }

            .note-textarea {
                flex: 1;
                width: 100%;
                background-color: var(--color-input-background, #2a2a2a);
                border: 1px solid var(--color-input-border, #444);
                border-radius: var(--radius-lg);
                padding: 0.75rem;
                color: #fff;
                font-size: 0.9375rem;
                line-height: 1.6;
                outline: none;
                transition: border-color 0.2s ease;
                font-family: inherit;
                resize: none;
            }

            .note-textarea:focus {
                border-color: var(--accent-color, #4a6da7);
            }

            .authorship {
                flex-shrink: 0;
                padding: var(--space-lg) var(--space-4xl);
                border-top: 1px solid var(--color-divider-subtle);
            }
        `,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NoteEditDialogComponent implements OnInit {
    noteContent = signal<string>('');

    /** What every way of closing hands back: the text to save, or nothing for a read-only note. */
    protected readonly closeResult = computed(() => (this.data.readonly ? undefined : { content: this.noteContent() }));

    public readonly dialogRef = inject<DialogRef<{ content: string }>>(DialogRef);
    public readonly data = inject<NoteEditDialogData>(DIALOG_DATA);
    private readonly cdr = inject(ChangeDetectorRef);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        // Initialize with the current note content
        this.noteContent.set(this.data.node.data.content || '');
        this.cdr.detectChanges();

        this.dialogRef.keydownEvents.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((event: KeyboardEvent) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                event.preventDefault();
                this.close();
            }
        });
    }

    close(): void {
        this.dialogRef.close(this.closeResult());
    }
}
