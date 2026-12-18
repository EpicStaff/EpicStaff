import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, AuthorshipDetailsComponent, HiddenItemLockComponent } from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, ResourceCode, UserSummary } from '@shared/models';
import { knownZone } from '@shared/utils';

import { UserPreferencesService } from '../../../../services/auth/user-preferences.service';
import { FileSizePipe } from '../../../../shared/pipes/file-size.pipe';
import { StorageGraph, StorageItemInfo } from '../../models/storage.models';

interface StorageDetailsDialogData extends StorageItemInfo {
    usedIn?: StorageGraph[];
}

@Component({
    selector: 'app-storage-details-dialog',
    imports: [
        AppSvgIconComponent,
        AuthorshipDetailsComponent,
        MatTooltipModule,
        FileSizePipe,
        HasPermissionDirective,
        HiddenItemLockComponent,
    ],
    templateUrl: './storage-details-dialog.component.html',
    styleUrls: ['./storage-details-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class StorageDetailsDialogComponent {
    readonly dialogRef = inject(DialogRef<void>);
    readonly data = inject<StorageDetailsDialogData>(DIALOG_DATA);
    private readonly displayZone = inject(UserPreferencesService).displayZone;

    // `/storage/info/` always sends the authorship fields, but the shared storage item type keeps them
    // optional; a missing value is rendered like a null one (the shared block shows "—").
    protected readonly owner: UserSummary | null = this.data.created_by ?? null;
    protected readonly createdAt: string | null = this.data.created_at ?? null;
    protected readonly lastEditor: UserSummary | null = this.data.last_edited_by ?? null;
    protected readonly lastEditedAt: string | null = this.data.last_edited_at ?? null;

    get modifiedAt(): string {
        return this.formatDate(this.data.modified);
    }

    get usedInFlows(): StorageGraph[] {
        return this.data.usedIn ?? [];
    }

    get title(): string {
        return this.data.type === 'folder' ? 'Folder Details' : 'File Details';
    }

    get typeLabel(): string {
        if (this.data.type === 'folder') {
            return 'folder';
        }
        const ext = this.data.name?.split('.').pop()?.toLowerCase();
        return ext || 'file';
    }

    get sizeBytes(): number {
        return this.data.size ?? 0;
    }

    get storagePath(): string {
        const path = this.data.path?.replace(/^\/+/, '') ?? '';
        return path;
    }

    async copyPath(): Promise<void> {
        try {
            await navigator.clipboard.writeText(this.storagePath);
        } catch {
            // no-op
        }
    }

    close(): void {
        this.dialogRef.close();
    }

    private formatDate(value?: string): string {
        if (!value) return '-';
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) {
            return value;
        }
        return date.toLocaleDateString('en-US', {
            month: 'short',
            day: 'numeric',
            year: 'numeric',
            timeZone: knownZone(this.displayZone()),
        });
    }

    protected readonly ActionCode = ActionCode;
    protected readonly ResourceCode = ResourceCode;
}
