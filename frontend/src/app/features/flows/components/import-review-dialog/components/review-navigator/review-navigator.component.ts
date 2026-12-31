import { Dialog } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, inject, ViewChild } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, CopyFieldComponent, dialogShellConfig } from '@shared/components';

import { ReviewPythonCode } from '../../../../../../core/models/review-item.model';
import { CodeEditorComponent } from '../../../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import {
    CodeFileDetailsDialogComponent,
    CodeFileDetailsDialogData,
} from '../../../code-file-details-dialog/code-file-details-dialog.component';
import { CodeReviewableEntry, McpReviewableEntry } from '../../model/review-entry.model';
import { ReviewSessionStore } from '../../review-session.store';

@Component({
    selector: 'app-review-navigator',
    imports: [AppSvgIconComponent, MatTooltipModule, CodeEditorComponent, CopyFieldComponent],
    templateUrl: './review-navigator.component.html',
    styleUrls: ['./review-navigator.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReviewNavigatorComponent {
    protected readonly store = inject(ReviewSessionStore);
    private readonly dialog = inject(Dialog);

    @ViewChild('codeEditor') private codeEditorRef?: CodeEditorComponent;

    public librariesCount(code: ReviewPythonCode | undefined): number {
        return this.librariesList(code).length;
    }

    private librariesList(code: ReviewPythonCode | undefined): string[] {
        if (typeof code?.libraries !== 'string') return [];
        return code.libraries.split(/\s+/).filter(Boolean);
    }

    /** The secrets an entry names; what the import will do with each is shown in the dialog's Secret list. */
    public secretNamesText(entry: CodeReviewableEntry | McpReviewableEntry): string {
        return entry.secretNames.join(', ');
    }

    public openFileDetails(entry: CodeReviewableEntry): void {
        this.dialog.open<void, CodeFileDetailsDialogData>(
            CodeFileDetailsDialogComponent,
            dialogShellConfig({
                data: {
                    entrypoint: entry.code.entrypoint,
                    libraries: this.librariesList(entry.code),
                },
            })
        );
    }

    public copyCurrentCode(): void {
        this.codeEditorRef?.copyCode();
    }
}
