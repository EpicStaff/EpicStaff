import { DIALOG_DATA } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { of, Subject } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import {
    clickBackdrop,
    closeResults,
    createFakeDialogRef,
    FakeDialogRef,
    pressEscape,
    provideFakeDialogRef,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { StorageTreeResponse, StorageUploadOutcome } from '../../models/storage.models';
import { StorageApiService } from '../../services/storage-api.service';
import { StorageUploadService } from '../../services/storage-upload.service';
import { CreateFolderDialogComponent } from './create-folder-dialog.component';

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

/** Cancel, Esc and the backdrop all reach the dialog through its shell. */
describe('CreateFolderDialogComponent dismissal', () => {
    let fixture: ComponentFixture<CreateFolderDialogComponent>;
    let component: CreateFolderDialogComponent;
    let dialogRef: FakeDialogRef;
    let close: FakeDialogRef['close'];
    let confirm: ReturnType<typeof vi.fn>;
    let confirmAnswer: Subject<ConfirmationResult>;
    let uploadOutcomes: Subject<StorageUploadOutcome>;

    beforeEach(() => {
        dialogRef = createFakeDialogRef();
        close = dialogRef.close;
        confirmAnswer = new Subject();
        confirm = vi.fn(() => confirmAnswer);
        uploadOutcomes = new Subject();

        vi.stubGlobal('ResizeObserver', ResizeObserverStub);

        TestBed.configureTestingModule({
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                provideFakeDialogRef(dialogRef),
                { provide: DIALOG_DATA, useValue: {} },
                {
                    provide: StorageApiService,
                    useValue: {
                        tree: () => of(EMPTY_STORAGE_TREE),
                        getUploadLimits: () => of(null),
                    } as unknown as StorageApiService,
                },
                {
                    provide: StorageUploadService,
                    useValue: {
                        uploadEach: () => uploadOutcomes,
                        confirmUploadPlan: (_targetPath: string, files: File[]) => of(files),
                    } as unknown as StorageUploadService,
                },
                { provide: ConfirmationDialogService, useValue: { confirm } as unknown as ConfirmationDialogService },
                { provide: ToastService, useValue: { error: vi.fn() } as unknown as ToastService },
            ],
        });
        fixture = TestBed.createComponent(CreateFolderDialogComponent);
        component = fixture.componentInstance;
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function clickCancel(): void {
        Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('header button'))
            .find((button) => button.textContent?.trim() === 'Cancel')!
            .click();
    }

    function file(name: string): File {
        return new File(['content'], name, { type: 'text/plain' });
    }

    function startUpload(files: File[]): void {
        component.files.set(files);
        component.onConfirm();
        fixture.detectChanges();
        expect(component.isUploading()).toBe(true);
    }

    function landed(uploaded: File): void {
        uploadOutcomes.next({ ok: true, file: uploaded, result: { type: 'file', path: uploaded.name, size: 7 } });
        fixture.detectChanges();
    }

    it.each([
        { label: 'backdrop click', dismiss: () => clickBackdrop(dialogRef) },
        { label: 'Escape', dismiss: () => pressEscape(dialogRef) },
        { label: 'the Cancel button', dismiss: () => clickCancel() },
    ])('asks before closing on $label while uploading', ({ dismiss }) => {
        startUpload([file('a.txt')]);

        dismiss();

        expect(confirm).toHaveBeenCalledTimes(1);
        expect(close).not.toHaveBeenCalled();
    });

    it('stays open and keeps uploading when the user declines', () => {
        startUpload([file('a.txt')]);
        clickBackdrop(dialogRef);

        confirmAnswer.next(false);

        expect(close).not.toHaveBeenCalled();
        expect(component.isUploading()).toBe(true);
    });

    it('reports the files that landed so far when the user closes anyway', () => {
        const first = file('a.txt');
        startUpload([first, file('b.txt'), file('c.txt')]);
        landed(first);

        clickBackdrop(dialogRef);
        confirmAnswer.next(true);

        expect(closeResults(close)).toEqual([{ type: 'upload', count: 1 }]);
    });

    it('reports an upload even with nothing counted, so the opener reloads its tree', () => {
        startUpload([file('a.txt')]);

        pressEscape(dialogRef);
        confirmAnswer.next(true);

        expect(closeResults(close)).toEqual([{ type: 'upload', count: 0 }]);
    });

    it('closes once the question is answered when the batch succeeded meanwhile', () => {
        const only = file('a.txt');
        startUpload([only]);
        clickBackdrop(dialogRef);

        landed(only);
        uploadOutcomes.complete();
        expect(close).not.toHaveBeenCalled();

        confirmAnswer.next(false);
        expect(closeResults(close)).toEqual([{ type: 'upload', count: 1 }]);
    });

    it('counts earlier attempts when a later dismissal closes the dialog', () => {
        const good = file('a.txt');
        const bad = file('b.txt');
        startUpload([good, bad]);
        landed(good);
        uploadOutcomes.next({ ok: false, file: bad, error: new Error('rejected') });
        uploadOutcomes.complete();
        fixture.detectChanges();
        expect(component.isUploading()).toBe(false);
        expect(component.files()).toEqual([bad]);

        pressEscape(dialogRef);

        expect(confirm).not.toHaveBeenCalled();
        expect(closeResults(close)).toEqual([{ type: 'upload', count: 1 }]);
    });
});
