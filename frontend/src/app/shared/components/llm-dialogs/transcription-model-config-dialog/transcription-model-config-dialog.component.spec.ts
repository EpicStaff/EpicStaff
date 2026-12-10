import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { LLMLibraryService, SecretsApiService, TranscriptionConfigStorageService } from '@shared/services';
import { NEVER, Observable, of, Subject, throwError } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { TranscriptionModelConfigDialogComponent } from './transcription-model-config-dialog.component';

const EDITED_CONFIG = {
    id: 5,
    custom_name: 'meeting-transcriber',
    api_key_secret_id: 4,
    realtime_transcription_model: 9,
};

/** The 400 the backend sends when a write would change where a secret goes and the caller lacks Secrets "Use". */
const SECRET_USE_REFUSAL = new HttpErrorResponse({
    status: 400,
    error: {
        type: 'client_error',
        errors: [
            {
                code: 'invalid',
                detail:
                    'Changing the secrets referenced here requires the "Use" permission on Secrets. ' +
                    'The existing selection was left unchanged. Ask an organization admin to grant it.',
                attr: 'api_key_secret_id',
                context: null,
            },
        ],
    },
});

/** The refusal as the banner shows it: the field label in words, the backend's sentence unchanged. */
const SHOWN_REFUSAL =
    'API key secret: Changing the secrets referenced here requires the "Use" permission on Secrets. ' +
    'The existing selection was left unchanged. Ask an organization admin to grant it.';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

type Save = () => Observable<unknown>;

interface Rendered {
    fixture: ComponentFixture<TranscriptionModelConfigDialogComponent>;
    toastError: ReturnType<typeof vi.fn>;
}

/** Renders the dialog through its template; a save not given here stays in flight. */
function render(
    dialogData: { configId?: number },
    createConfig: Save = () => NEVER,
    updateConfig: Save = () => NEVER
): Rendered {
    const toastError = vi.fn();
    TestBed.configureTestingModule({
        providers: [
            {
                provide: DialogRef,
                useValue: { keydownEvents: new Subject<KeyboardEvent>(), close: vi.fn() } as unknown as DialogRef,
            },
            { provide: DIALOG_DATA, useValue: dialogData },
            {
                provide: TranscriptionConfigStorageService,
                useValue: {
                    getConfigById: () => of(EDITED_CONFIG),
                    createConfig,
                    updateConfig,
                } as unknown as TranscriptionConfigStorageService,
            },
            { provide: LLMLibraryService, useValue: { loadModels: () => of([]) } as unknown as LLMLibraryService },
            {
                provide: SecretsApiService,
                useValue: { getSecrets: () => of([]), getBinnedSecrets: () => of([]) } as unknown as SecretsApiService,
            },
            { provide: ToastService, useValue: { success: vi.fn(), error: toastError } as unknown as ToastService },
        ],
    });
    const fixture = TestBed.createComponent(TranscriptionModelConfigDialogComponent);
    fixture.detectChanges();
    return { fixture, toastError };
}

function save(fixture: ComponentFixture<TranscriptionModelConfigDialogComponent>): void {
    fixture.componentInstance.onSave();
    fixture.detectChanges();
}

function bannerText(fixture: ComponentFixture<TranscriptionModelConfigDialogComponent>): string {
    const banner = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('app-error-banner');
    return banner && !banner.hidden ? (banner.textContent ?? '').trim() : '';
}

describe('TranscriptionModelConfigDialogComponent save errors', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('keeps the dialog open with the server message when saving changes is refused with 400', () => {
        const { fixture, toastError } = render({ configId: EDITED_CONFIG.id }, undefined, () =>
            throwError(() => SECRET_USE_REFUSAL)
        );

        save(fixture);

        expect(bannerText(fixture)).toBe(SHOWN_REFUSAL);
        expect(toastError).not.toHaveBeenCalled();
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });
});
