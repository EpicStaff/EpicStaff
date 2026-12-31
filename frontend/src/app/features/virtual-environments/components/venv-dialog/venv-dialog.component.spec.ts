import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { forbiddenInterceptor } from '../../../../core/interceptors/forbidden.interceptor';
import { CurrentUserRefreshService } from '../../../../services/auth/current-user-refresh.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef, FakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { entityRefusalEnvelope } from '../../../../shared/testing/error-envelope.testing';
import { CreateVenvRequest, Venv, VenvLib } from '../../models/venv.model';
import { VenvDialogComponent, VenvDialogData } from './venv-dialog.component';

const VENVS_URL = '/api/venvs/';

// jsdom has no ResizeObserver; app-button's collapse directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function storedVenv(libs: VenvLib[]): Venv {
    return {
        id: 7,
        name: 'ml base',
        libs,
        status: 'completed',
        error: null,
        owner: null,
        created_at: null,
        is_favorite: false,
    };
}

describe('VenvDialogComponent library rows', () => {
    let fixture: ComponentFixture<VenvDialogComponent>;
    let httpMock: HttpTestingController;
    let dialogRef: FakeDialogRef;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
    });

    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    function open(data: VenvDialogData): void {
        TestBed.configureTestingModule({
            imports: [VenvDialogComponent],
            providers: [
                // The app's 403 handling, so a refusal is told once, whoever tells it.
                provideHttpClient(withInterceptors([forbiddenInterceptor])),
                provideHttpClientTesting(),
                { provide: CurrentUserRefreshService, useValue: { handleForbidden: vi.fn() } },
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: DialogRef,
                    useValue: dialogRef as unknown as DialogRef,
                },
                { provide: DIALOG_DATA, useValue: data },
                { provide: ToastService, useValue: { error: vi.fn() } as unknown as ToastService },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(VenvDialogComponent);
        fixture.detectChanges();
    }

    function row(index: number): HTMLElement {
        const rows = (fixture.nativeElement as HTMLElement).querySelectorAll('tbody tr');
        const found = rows.item(index);
        if (!found) throw new Error(`no library row at index ${index}`);
        return found as HTMLElement;
    }

    function cell(
        index: number,
        label: 'Library name' | 'Description' | 'Version' | 'Specification'
    ): HTMLInputElement {
        const input = row(index).querySelector(`input[aria-label="${label}"]`);
        if (!input) throw new Error(`no "${label}" input in row ${index}`);
        return input as HTMLInputElement;
    }

    function type(index: number, label: 'Library name' | 'Version' | 'Specification', value: string): void {
        const input = cell(index, label);
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function addRow(): void {
        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.venv-dialog__add-lib')?.click();
        fixture.detectChanges();
    }

    function save(): void {
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('app-button[type="primary"] button')
            ?.click();
        fixture.detectChanges();
    }

    function savedBody(): CreateVenvRequest {
        return httpMock.expectOne(VENVS_URL).request.body as CreateVenvRequest;
    }

    function nameVenv(value: string): void {
        const input = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>('input#venv-dialog-name');
        if (!input) throw new Error('no venv name input');
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    // One library declared the way a user declares it: name first, then whatever of the two
    // version fields they care about.
    function declare(name: string, version: string, specification: string): void {
        nameVenv('ml base');
        addRow();
        type(0, 'Library name', name);
        if (version) type(0, 'Version', version);
        if (specification) type(0, 'Specification', specification);
    }

    it('posts a new library with the padding trimmed and the version kept beside its specifier set', () => {
        open({});
        declare('  requests  ', '1.5', '  !=1.2,>=1.0,<=1.8  ');

        save();

        expect(savedBody().libs).toEqual([
            {
                name: 'requests',
                version: '1.5',
                specification: '!=1.2,>=1.0,<=1.8',
                description: null,
                is_custom: false,
            },
        ]);
    });

    it('sends a stored specifier set back unchanged when nothing in the row was edited', () => {
        const specification = '!=1.2,>=1.0,<=1.8';
        // Failed, so the unchanged libraries are still sent: saving is how its build is tried again.
        open({
            venv: {
                ...storedVenv([
                    { name: 'requests', version: '1.5', specification, description: null, is_custom: false },
                ]),
                status: 'failed',
            },
        });

        save();

        const request = httpMock.expectOne(VENVS_URL + '7/');
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({
            name: 'ml base',
            libs: [{ name: 'requests', version: '1.5', specification, description: null, is_custom: false }],
        });
        request.flush(
            storedVenv([{ name: 'requests', version: '1.5', specification, description: null, is_custom: false }])
        );
    });

    it.each([
        {
            shape: 'name only: the resolver picks a version',
            version: '',
            specification: '',
            expected: { name: 'requests', version: null, specification: '', description: null, is_custom: false },
        },
        {
            shape: 'name and version: that version is pinned',
            version: '2.31.0',
            specification: '',
            expected: { name: 'requests', version: '2.31.0', specification: '', description: null, is_custom: false },
        },
        {
            shape: 'name and specification: the resolver picks inside the set',
            version: '',
            specification: '!=1.2,>=1.0,<=1.8',
            expected: {
                name: 'requests',
                version: null,
                specification: '!=1.2,>=1.0,<=1.8',
                description: null,
                is_custom: false,
            },
        },
    ])('posts $shape', ({ version, specification, expected }) => {
        open({});
        declare('requests', version, specification);

        save();

        expect(savedBody().libs).toEqual([expected]);
    });

    it.each(['>=1.0', '==1.2.*', '~=1.4.2', '>=1.0, <2.0'])('accepts the specifier set %s', (specification) => {
        open({});
        declare('requests', '', specification);

        save();

        expect(savedBody().libs[0].specification).toBe(specification);
    });

    it.each([
        { version: '', specification: '>=1.0 <2.0', invalid: 'Specification' as const },
        { version: '', specification: '1.0', invalid: 'Specification' as const },
        { version: '', specification: '>=', invalid: 'Specification' as const },
        { version: '', specification: 'latest', invalid: 'Specification' as const },
        { version: '', specification: '=>1.0', invalid: 'Specification' as const },
        { version: '', specification: '>=1.0,', invalid: 'Specification' as const },
        { version: 'newest', specification: '', invalid: 'Version' as const },
    ])(
        'refuses to save the version "$version" / specifier set "$specification"',
        ({ version, specification, invalid }) => {
            open({});
            declare('requests', version, specification);

            save();

            httpMock.expectNone(VENVS_URL);
            expect(cell(0, invalid).classList).toContain('venv-dialog__cell-input--invalid');
        }
    );

    it('tells a refusal for file access the user lacks once, with the files it names', () => {
        const message = "Can't change the libraries of 'ml base': code in it runs with file access you don't have.";
        open({
            venv: storedVenv([
                { name: 'requests', version: '1.5', specification: '>=1.0', description: null, is_custom: false },
            ]),
        });

        save();
        httpMock.expectOne(`${VENVS_URL}7/`).flush(
            entityRefusalEnvelope(message, {
                denied_entities: [{ entity_type: 'file', id: 3, name: 'report.csv', action: 'delete' }],
                has_hidden_denied_entities: true,
            }),
            { status: 403, statusText: '' }
        );

        expect(TestBed.inject(ToastService).error).toHaveBeenCalledExactlyOnceWith(
            `${message} Not allowed: File "report.csv" … and some you don't have access to.`
        );
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('saves only the rename of a venv whose libraries are locked', () => {
        const requests: VenvLib = {
            name: 'requests',
            version: '1.5',
            specification: '>=1.0',
            description: null,
            is_custom: false,
        };
        const lock = 'You can rename it, but not change its libraries.';
        open({ venv: { ...storedVenv([requests]), libs_lock: lock } });
        const host = fixture.nativeElement as HTMLElement;
        expect(
            (['Library name', 'Version', 'Specification', 'Description'] as const).map(
                (label) => cell(0, label).disabled
            )
        ).toEqual([true, true, true, true]);
        expect(host.querySelector<HTMLInputElement>('input[aria-label="Custom library"]')?.disabled).toBe(true);
        expect(host.querySelector<HTMLButtonElement>('button[aria-label="Remove library"]')?.disabled).toBe(true);
        expect(host.querySelector<HTMLButtonElement>('.venv-dialog__add-lib')?.hidden).toBe(true);
        nameVenv('ml renamed');

        save();

        const request = httpMock.expectOne(`${VENVS_URL}7/`);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ name: 'ml renamed' });
        request.flush({ ...storedVenv([requests]), name: 'ml renamed', libs_lock: lock });
    });

    it.each([null, undefined])('keeps the libraries editable when libs_lock is %s', (libsLock) => {
        open({
            venv: {
                ...storedVenv([
                    { name: 'requests', version: '1.5', specification: '>=1.0', description: null, is_custom: false },
                ]),
                libs_lock: libsLock,
            },
        });
        const host = fixture.nativeElement as HTMLElement;

        expect(cell(0, 'Version').disabled).toBe(false);
        expect(host.querySelector<HTMLInputElement>('input[aria-label="Custom library"]')?.disabled).toBe(false);
        expect(host.querySelector<HTMLButtonElement>('.venv-dialog__add-lib')?.hidden).toBe(false);
    });

    function updatableLibs(): VenvLib[] {
        return [
            {
                name: 'pandas',
                version: '2.1.0',
                specification: '>=2.0',
                available_version: '2.2.0',
                description: null,
                is_custom: false,
            },
            {
                name: 'requests',
                version: '2.31.0',
                specification: '>=2.0',
                available_version: '2.33.0',
                description: null,
                is_custom: false,
            },
            { name: 'numpy', version: '2.0.0', specification: '>=1.0', description: null, is_custom: false },
        ];
    }

    function updateButtons(): HTMLButtonElement[] {
        return Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
                '[data-test="venv-dialog-update-button"]'
            )
        );
    }

    it('sets one library to its available version, and sends it with the save', () => {
        open({ venv: storedVenv(updatableLibs()) });
        expect(updateButtons()).toHaveLength(2);

        updateButtons()[0].click();
        fixture.detectChanges();
        save();

        const request = httpMock.expectOne(`${VENVS_URL}7/`);
        expect((request.request.body as CreateVenvRequest).libs.map((lib) => lib.version)).toEqual([
            '2.2.0',
            '2.31.0',
            '2.0.0',
        ]);
        request.flush(storedVenv(updatableLibs()));
    });

    it('sets every library with an update to its available version at once', () => {
        open({ venv: storedVenv(updatableLibs()) });

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('[data-test="venv-dialog-update-all-button"] button')!
            .click();
        fixture.detectChanges();

        expect(updateButtons()).toEqual([]);
        expect(cell(0, 'Version').value).toBe('2.2.0');
        expect(cell(1, 'Version').value).toBe('2.33.0');
        expect(cell(2, 'Version').value).toBe('2.0.0');
    });

    it('offers no update while the libraries are locked', () => {
        open({ venv: { ...storedVenv(updatableLibs()), libs_lock: 'Locked by a grant.' } });

        expect(updateButtons()).toEqual([]);
    });

    it('sends no libraries when a built venv is saved without changing them, so it is not rebuilt', () => {
        open({ venv: storedVenv(updatableLibs()) });
        nameVenv('ml renamed');

        save();

        const request = httpMock.expectOne(`${VENVS_URL}7/`);
        expect(request.request.body).toEqual({ name: 'ml renamed' });
        request.flush({ ...storedVenv(updatableLibs()), name: 'ml renamed' });
    });

    it('sends the libraries once a row was changed', () => {
        open({ venv: storedVenv(updatableLibs()) });
        type(2, 'Specification', '>=1.0,<3');

        save();

        const request = httpMock.expectOne(`${VENVS_URL}7/`);
        expect((request.request.body as CreateVenvRequest).libs?.map((lib) => lib.specification)).toEqual([
            '>=2.0',
            '>=2.0',
            '>=1.0,<3',
        ]);
        request.flush(storedVenv(updatableLibs()));
    });
});
