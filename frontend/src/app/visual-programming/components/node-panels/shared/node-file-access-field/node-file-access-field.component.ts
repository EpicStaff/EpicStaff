import { Dialog } from '@angular/cdk/dialog';
import { Component, DestroyRef, forwardRef, inject, input, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import {
    ConfirmationDialogService,
    MachineFileAccessListComponent,
    MachineFileAccessRow,
    MachineFileTreeNode,
} from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { filter, take } from 'rxjs';

import {
    CreateFolderDialogComponent,
    CreateFolderDialogResult,
} from '../../../../../features/files/components/create-folder-dialog/create-folder-dialog.component';
import { StorageApiService } from '../../../../../features/files/services/storage-api.service';
import { PermissionsService } from '../../../../../services/auth/permissions.service';

type FileAction = 'list' | 'view' | 'edit' | 'delete';

const REMOVE_ALL_DIALOG = {
    title: 'Remove all files & folders?',
    message: 'You are about to remove all files and folders from this node.',
    confirmText: 'Remove All',
    cancelText: 'Cancel',
    type: 'warning',
    cautionTitle: 'Attention',
    caution: 'Once the flow is saved, this node <strong>loses access</strong> to these files and folders.',
    isShownBorder: true,
} as const;

/**
 * A node's file access list as a form control: the shared machine file access list with the storage tree to pick
 * from, "Add files to storage" and "Remove all files". The value is the node's rows; `undefined` (a node of a version
 * older than file access lists) shows as an empty list. Rows of files the user can't see are always kept.
 */
@Component({
    selector: 'app-node-file-access-field',
    imports: [MachineFileAccessListComponent],
    providers: [
        { provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => NodeFileAccessFieldComponent), multi: true },
    ],
    template: `
        <app-machine-file-access-list
            [rows]="rows()"
            [availableActions]="availableActions()"
            [fileTree]="fileTree()"
            [readonly]="readonly() || isDisabled()"
            [lockedReason]="lockedReason()"
            [refusal]="refusal()"
            (rowsChange)="onRowsChange($event)"
            (addFiles)="openAddFiles()"
            (removeAll)="removeAll()"
        />
    `,
})
export class NodeFileAccessFieldComponent implements ControlValueAccessor, OnInit {
    /** The columns offered; a file extractor or audio node may only view (`['view']`). */
    readonly availableActions = input<readonly FileAction[]>(['list', 'view', 'edit', 'delete']);
    readonly readonly = input(false);
    /** Why the list can't be changed; shown above it. */
    readonly lockedReason = input<string | null>(null);
    /** The backend's refusal of the last save, shown above the list. */
    readonly refusal = input<string | null>(null);

    protected readonly rows = signal<MachineFileAccessRow[]>([]);
    protected readonly fileTree = signal<readonly MachineFileTreeNode[]>([]);
    protected readonly isDisabled = signal(false);

    private readonly storageApi = inject(StorageApiService);
    private readonly permissions = inject(PermissionsService);
    private readonly dialog = inject(Dialog);
    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly destroyRef = inject(DestroyRef);
    private onChange: (rows: MachineFileAccessRow[]) => void = () => undefined;
    private onTouched: () => void = () => undefined;

    ngOnInit(): void {
        this.loadFileTree();
    }

    writeValue(rows: MachineFileAccessRow[] | null | undefined): void {
        this.rows.set(rows ?? []);
    }

    registerOnChange(onChange: (rows: MachineFileAccessRow[]) => void): void {
        this.onChange = onChange;
    }

    registerOnTouched(onTouched: () => void): void {
        this.onTouched = onTouched;
    }

    setDisabledState(isDisabled: boolean): void {
        this.isDisabled.set(isDisabled);
    }

    protected onRowsChange(rows: MachineFileAccessRow[]): void {
        this.rows.set(rows);
        this.onChange(rows);
        this.onTouched();
    }

    protected openAddFiles(): void {
        this.dialog
            .open<CreateFolderDialogResult>(CreateFolderDialogComponent)
            .closed.pipe(take(1), takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result?.type === 'upload') this.loadFileTree();
            });
    }

    /** Confirmed, drops every row but those of files the user can't see: they are not the user's to remove. */
    protected removeAll(): void {
        this.confirmation
            .confirm({ ...REMOVE_ALL_DIALOG })
            .pipe(
                take(1),
                filter((confirmed) => confirmed === true),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.onRowsChange(this.rows().filter((row) => row.storage_file === null)));
    }

    /** The files a row may be picked from; none without Files: View (the tree would be refused). */
    private loadFileTree(): void {
        if (!this.permissions.can(ResourceCode.Files, ActionCode.Read)) return;
        this.storageApi
            .tree()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (response) => this.fileTree.set(response.tree.children ?? []),
                error: () => this.fileTree.set([]),
            });
    }
}
