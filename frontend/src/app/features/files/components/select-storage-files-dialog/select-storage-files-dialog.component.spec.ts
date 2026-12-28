import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { Observable, of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import {
    closeResults,
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { StorageTreeResponse, StorageUploadBatchResult } from '../../models/storage.models';
import { StorageApiService } from '../../services/storage-api.service';
import { StorageUploadService } from '../../services/storage-upload.service';
import {
    SelectStorageFilesDialogComponent,
    SelectStorageFilesDialogData,
} from './select-storage-files-dialog.component';

const EMPTY_STORAGE_TREE: StorageTreeResponse = {
    path: '',
    truncated: false,
    tree: {
        id: null,
        name: '',
        path: '',
        type: 'folder',
        size: 0,
        modified: null,
        children: [],
        created_at: null,
        created_by: null,
        last_edited_by: null,
        last_edited_at: null,
    },
};

// jsdom has no ResizeObserver; the overflow tooltips of the shell and its buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('SelectStorageFilesDialogComponent dismissal', () => {
    let fixture: ComponentFixture<SelectStorageFilesDialogComponent>;
    let dialogRef: FakeDialogRef;
    let confirm: ReturnType<typeof vi.fn<() => Observable<ConfirmationResult>>>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
        confirm = vi.fn<() => Observable<ConfirmationResult>>();
        const data: SelectStorageFilesDialogData = { flowId: 3, flowName: 'Orders' };

        TestBed.configureTestingModule({
            imports: [SelectStorageFilesDialogComponent],
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: DialogRef,
                    useValue: dialogRef,
                },
                { provide: DIALOG_DATA, useValue: data },
                {
                    provide: StorageApiService,
                    useValue: {
                        getUploadLimits: () => of(null),
                        getGraphFiles: () => of([]),
                        tree: () => of(EMPTY_STORAGE_TREE),
                    },
                },
                {
                    provide: StorageUploadService,
                    useValue: {
                        confirmUploadPlan: (_targetPath: string, files: File[]) => of(files),
                        // Never answers: the upload stays in progress.
                        uploadMany: () => new Subject<StorageUploadBatchResult>(),
                    },
                },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                { provide: Dialog, useValue: { open: vi.fn() } },
                { provide: PermissionsService, useValue: { can: () => true } },
            ],
        });
        fixture = TestBed.createComponent(SelectStorageFilesDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function startUpload(): void {
        const dropped = [new File(['content'], 'a.txt', { type: 'text/plain' })] as unknown as FileList;
        fixture.debugElement.query(By.css('app-drag-drop-area')).triggerEventHandler('filesDropped', dropped);
        fixture.detectChanges();
    }

    const dismissals: [string, () => void][] = [
        [
            'Cancel',
            () =>
                Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('header button'))
                    .find((button) => button.textContent?.trim() === 'Cancel')!
                    .click(),
        ],
        [
            'Escape',
            () => dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })),
        ],
        ['a backdrop click', () => dialogRef.backdropClick.next(new MouseEvent('click'))],
    ];

    // The opener reads `changed` to decide whether to reload the flow's files.
    it.each(dismissals)('closes on %s without asking, reporting no change, while nothing uploads', (_case, dismiss) => {
        dismiss();

        expect(confirm).not.toHaveBeenCalled();
        expect(closeResults(dialogRef.close)).toEqual([{ changed: false }]);
    });

    it.each(dismissals)('asks on %s while uploading and closes only on yes', (_case, dismiss) => {
        startUpload();
        confirm.mockReturnValueOnce(of(false));

        dismiss();
        expect(dialogRef.close).not.toHaveBeenCalled();

        confirm.mockReturnValueOnce(of(true));
        dismiss();

        expect(confirm).toHaveBeenCalledTimes(2);
        expect(closeResults(dialogRef.close)).toEqual([{ changed: false }]);
    });
});
