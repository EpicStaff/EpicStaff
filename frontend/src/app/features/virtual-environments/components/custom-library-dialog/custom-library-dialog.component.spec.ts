import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef, FakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CustomLibrary, Wheel, WheelStatus } from '../../models/custom-library.model';
import { CustomLibraryDialogComponent, CustomLibraryDialogData } from './custom-library-dialog.component';

const API_URL = 'http://api/';
const LIBRARIES_URL = `${API_URL}custom-libraries/`;

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function library(): CustomLibrary {
    return {
        id: 7,
        name: 'acme-utils',
        owner: null,
        status: 'completed',
        error: null,
        created_at: '2026-01-02T03:04:05Z',
        updated_at: '2026-01-02T03:04:05Z',
        is_favorite: false,
    };
}

function wheel(id: number, status: WheelStatus, version: string | null): Wheel {
    return {
        id,
        version,
        status,
        error: null,
        source_filename: null,
        wheel_filename: `acme_utils-${version ?? '0'}-py3-none-any.whl`,
        created_at: '2026-01-02T03:04:05Z',
    };
}

function chosenFile(name: string): File {
    return new File(['payload'], name);
}

describe('CustomLibraryDialogComponent', () => {
    let fixture: ComponentFixture<CustomLibraryDialogComponent>;
    let host: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: FakeDialogRef;
    let toastError: ReturnType<typeof vi.fn>;

    function open(data: CustomLibraryDialogData | null): void {
        TestBed.configureTestingModule({
            imports: [CustomLibraryDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                {
                    provide: DialogRef,
                    useValue: dialogRef,
                },
                { provide: DIALOG_DATA, useValue: data },
                { provide: ToastService, useValue: { success: vi.fn(), error: toastError } },
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CustomLibraryDialogComponent);
        host = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    /** Pick files in the dialog's own picker, the way the browser hands them over. */
    function choose(...files: File[]): void {
        const input = host.querySelector<HTMLInputElement>('.custom-library-dialog__file-input')!;
        Object.defineProperty(input, 'files', { value: files, configurable: true });
        input.dispatchEvent(new Event('change'));
        fixture.detectChanges();
    }

    function footerButton(caption: string): HTMLButtonElement {
        return Array.from(host.querySelectorAll<HTMLButtonElement>('footer button')).find((button) =>
            button.textContent!.includes(caption)
        )!;
    }

    function closeButton(): HTMLButtonElement {
        return host.querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!;
    }

    function submit(caption = 'Create library'): void {
        footerButton(caption).click();
        fixture.detectChanges();
    }

    function rows(): HTMLElement[] {
        return Array.from(host.querySelectorAll<HTMLElement>('.custom-library-dialog__row'));
    }

    function rowFilenames(): string[] {
        return rows().map((row) => row.querySelector('.custom-library-dialog__file')!.textContent!.trim());
    }

    function removeRow(index: number): void {
        rows()[index].querySelector<HTMLElement>('.custom-library-dialog__icon-btn')!.click();
        fixture.detectChanges();
    }

    function uploadRequests(): TestRequest[] {
        return http.match((request) => request.method === 'POST' && request.url === `${LIBRARIES_URL}7/wheels/`);
    }

    function answerWheels(wheels: Wheel[]): void {
        const pending = http.match({ method: 'GET', url: `${LIBRARIES_URL}7/wheels/` });
        expect(pending).toHaveLength(1);
        pending[0].flush(wheels);
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
        toastError = vi.fn();
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('creates the library from the first file and uploads the rest one after another', () => {
        open(null);
        choose(chosenFile('acme_utils-1.0-py3-none-any.whl'), chosenFile('acme-utils-2.0.tar.gz'));

        submit();
        const create = http.expectOne({ method: 'POST', url: LIBRARIES_URL });
        expect(((create.request.body as FormData).get('file') as File).name).toBe('acme_utils-1.0-py3-none-any.whl');
        create.flush(library());
        fixture.detectChanges();

        const upload = uploadRequests();
        expect(upload).toHaveLength(1);
        expect(((upload[0].request.body as FormData).get('file') as File).name).toBe('acme-utils-2.0.tar.gz');

        upload[0].flush(wheel(2, 'declared', null));
        fixture.detectChanges();
        expect(dialogRef.close).toHaveBeenCalledWith(library());
    });

    it.each([
        ['another library', 'Other library', 'requests-2.32.3-py3-none-any.whl'],
        ['an unsupported file', 'Failed', 'setup.exe'],
        // A second copy of a version is not a broken file, so it is not labelled as a failure.
        ['a duplicate version', 'Duplicate', 'acme_utils-1.0-py3-none-any.whl'],
    ])('keeps %s out of what is sent and stays open on it, marked "%s"', (_kind, badgeLabel, filename) => {
        open(null);
        choose(chosenFile('acme_utils-1.0-py3-none-any.whl'), chosenFile(filename));

        submit();
        http.expectOne({ method: 'POST', url: LIBRARIES_URL }).flush(library());
        fixture.detectChanges();

        expect(uploadRequests()).toHaveLength(0);
        expect(dialogRef.close).not.toHaveBeenCalled();
        answerWheels([wheel(1, 'completed', '1.0')]);
        expect(rowFilenames()).toEqual(['acme_utils-1.0-py3-none-any.whl', filename]);
        const refusedBadge = rows()[1].querySelector('.custom-library-dialog__badge .status-badge__label');
        expect(refusedBadge?.textContent?.trim()).toBe(badgeLabel);
    });

    it('sends nothing until the changes are saved', () => {
        open({ library: library() });
        answerWheels([wheel(1, 'completed', '1.0')]);

        removeRow(0);
        choose(chosenFile('acme_utils-2.0-py3-none-any.whl'));
        expect(http.match(() => true)).toHaveLength(0);

        submit('Save changes');
        http.expectOne({ method: 'DELETE', url: `${LIBRARIES_URL}7/wheels/1/` }).flush(null, {
            status: 204,
            statusText: 'No Content',
        });
        fixture.detectChanges();
        uploadRequests()[0].flush(wheel(2, 'completed', '2.0'));
        fixture.detectChanges();

        expect(dialogRef.close).toHaveBeenCalledWith('changed');
    });

    it.each([
        ['Cancel', (): HTMLButtonElement => footerButton('Cancel')],
        ['the close button', (): HTMLButtonElement => closeButton()],
    ])('deletes nothing and reports no change when %s is pressed after a version was removed', (_how, button) => {
        open({ library: library() });
        answerWheels([wheel(1, 'completed', '1.0')]);

        removeRow(0);
        button().click();
        fixture.detectChanges();

        expect(http.match(() => true)).toHaveLength(0);
        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith(null);
    });

    it('tells the list behind about a library it created when the close button is pressed after a refused file', () => {
        open(null);
        choose(chosenFile('acme_utils-1.0-py3-none-any.whl'), chosenFile('setup.exe'));
        submit();
        http.expectOne({ method: 'POST', url: LIBRARIES_URL }).flush(library());
        fixture.detectChanges();
        answerWheels([wheel(1, 'completed', '1.0')]);
        expect(dialogRef.close).not.toHaveBeenCalled();

        closeButton().click();

        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith('changed');
    });
});
