import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ElevenLabsRealtimeConfig, GeminiRealtimeConfig, OpenAIRealtimeConfig } from '@shared/models';
import { SecretsApiService } from '@shared/services';
import { NEVER, Observable, of, Subject, throwError } from 'rxjs';

import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import { RealtimeProvider } from '../realtime-config-form/realtime-config-form.component';
import { RealtimeConfigDialogComponent, RealtimeConfigDialogData } from './realtime-config-dialog.component';

const NO_AUTHORSHIP = { created_by: null, created_at: null, last_edited_by: null, last_edited_at: null };

const OPENAI_CONFIG: OpenAIRealtimeConfig = {
    id: 1,
    custom_name: 'support-openai',
    api_key_secret_id: 4,
    model_name: 'gpt-realtime-1.5',
    base_url: null,
    transcription_model_name: 'whisper-1',
    transcription_api_key_secret_id: null,
    voice_recognition_prompt: null,
    ...NO_AUTHORSHIP,
};

const ELEVENLABS_CONFIG: ElevenLabsRealtimeConfig = {
    id: 2,
    custom_name: 'support-elevenlabs',
    api_key_secret_id: 4,
    model_name: 'eleven_turbo_v2_5',
    language: null,
    ...NO_AUTHORSHIP,
};

const GEMINI_CONFIG: GeminiRealtimeConfig = {
    id: 3,
    custom_name: 'support-gemini',
    api_key_secret_id: 4,
    model_name: 'gemini-3.1-flash-live-preview',
    voice_recognition_prompt: null,
    ...NO_AUTHORSHIP,
};

const STORED_CONFIGS = { openai: OPENAI_CONFIG, elevenlabs: ELEVENLABS_CONFIG, gemini: GEMINI_CONFIG };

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

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

type Save = () => Observable<unknown>;

interface StorageFake {
    updateConfig: Save;
}

/**
 * Renders the edit dialog for `provider`'s stored config; only that provider's storage answers through `save`, the
 * others stay in flight, so the dialog closes only when the save went to the right storage.
 */
function render(provider: RealtimeProvider, save: Save): ComponentFixture<RealtimeConfigDialogComponent> {
    const storages: Record<RealtimeProvider, StorageFake> = {
        openai: { updateConfig: () => NEVER },
        elevenlabs: { updateConfig: () => NEVER },
        gemini: { updateConfig: () => NEVER },
    };
    storages[provider].updateConfig = save;
    const data: RealtimeConfigDialogData = { provider, config: STORED_CONFIGS[provider] };

    TestBed.configureTestingModule({
        providers: [
            {
                provide: DialogRef,
                useValue: {
                    disableClose: false,
                    keydownEvents: new Subject<KeyboardEvent>(),
                    backdropClick: new Subject<MouseEvent>(),
                    close: vi.fn(),
                } as unknown as DialogRef,
            },
            { provide: DIALOG_DATA, useValue: data },
            { provide: OpenAIRealtimeConfigStorageService, useValue: storages.openai },
            { provide: ElevenLabsRealtimeConfigStorageService, useValue: storages.elevenlabs },
            { provide: GeminiRealtimeConfigStorageService, useValue: storages.gemini },
            {
                provide: SecretsApiService,
                useValue: { getSecrets: () => of([]), getBinnedSecrets: () => of([]) } as unknown as SecretsApiService,
            },
        ],
    });
    const fixture = TestBed.createComponent(RealtimeConfigDialogComponent);
    fixture.detectChanges();
    return fixture;
}

/** Clicks the footer's save button, as a user would. */
function submit(fixture: ComponentFixture<RealtimeConfigDialogComponent>): void {
    const saveButton = Array.from(
        (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('footer app-button')
    ).find((button) => button.textContent!.includes('Save changes'))!;
    saveButton.querySelector('button')!.click();
    fixture.detectChanges();
}

describe('RealtimeConfigDialogComponent save', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it.each<RealtimeProvider>(['openai', 'elevenlabs', 'gemini'])(
        'saves an edited %s config through that provider and closes with true',
        (provider) => {
            const fixture = render(provider, () => of(STORED_CONFIGS[provider]));

            submit(fixture);

            expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
        }
    );

    it('stays open when the server refuses the save', () => {
        const fixture = render('openai', () => throwError(() => SECRET_USE_REFUSAL));

        submit(fixture);

        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });
});

describe('RealtimeConfigDialogComponent closing', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    // A stray click next to the dialog keeps the edits.
    it('closes on Escape and ignores a backdrop click', () => {
        render('openai', () => NEVER);
        const dialogRef = TestBed.inject(DialogRef) as unknown as {
            close: ReturnType<typeof vi.fn>;
            disableClose: boolean;
            keydownEvents: Subject<KeyboardEvent>;
            backdropClick: Subject<MouseEvent>;
        };

        dialogRef.backdropClick.next(new MouseEvent('click'));
        // Otherwise the CDK would close it on the backdrop by itself.
        expect(dialogRef.disableClose).toBe(true);
        expect(dialogRef.close).not.toHaveBeenCalled();

        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));

        expect(dialogRef.close).toHaveBeenCalledOnce();
    });
});
