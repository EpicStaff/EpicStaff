import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ElevenLabsRealtimeConfig, GeminiRealtimeConfig, OpenAIRealtimeConfig } from '@shared/models';
import { SecretsApiService } from '@shared/services';
import { NEVER, Observable, of, throwError } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { createFakeDialogRef, FakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import { RealtimeConfig, RealtimeProvider } from '../realtime-config-form/realtime-config-form.component';
import { RealtimeConfigDialogComponent, RealtimeConfigDialogData } from './realtime-config-dialog.component';

const NO_AUTHORSHIP = { created_by: null, created_at: null, last_edited_by: null, last_edited_at: null };
const NO_REVIEW = { needs_review: false, review_reasons: [] };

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
    ...NO_REVIEW,
};

const ELEVENLABS_CONFIG: ElevenLabsRealtimeConfig = {
    id: 2,
    custom_name: 'support-elevenlabs',
    api_key_secret_id: 4,
    model_name: 'eleven_turbo_v2_5',
    language: null,
    ...NO_AUTHORSHIP,
    ...NO_REVIEW,
};

const GEMINI_CONFIG: GeminiRealtimeConfig = {
    id: 3,
    custom_name: 'support-gemini',
    api_key_secret_id: 4,
    model_name: 'gemini-3.1-flash-live-preview',
    voice_recognition_prompt: null,
    ...NO_AUTHORSHIP,
    ...NO_REVIEW,
};

/** Neither of its models is among `MODELS`. */
const STALE_CONFIG: OpenAIRealtimeConfig = {
    ...OPENAI_CONFIG,
    model_name: 'gpt-realtime-0',
    transcription_model_name: 'whisper-0',
    needs_review: true,
    review_reasons: [
        "Voice model 'gpt-realtime-0' is not available.",
        "Transcription model 'whisper-0' is not available.",
    ],
};

/** The server's answer to the form's request for the models. */
const MODELS = {
    openai: {
        models: [{ name: 'gpt-realtime-1.5', shutdown_date: null }],
        default_model: 'gpt-realtime-1.5',
        transcription_models: [{ name: 'whisper-1', shutdown_date: null }],
        default_transcription_model: 'whisper-1',
    },
    elevenlabs: { models: [], default_model: null },
    gemini: { models: [], default_model: null },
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
 * Renders the dialog for `config`, by default `provider`'s stored one, null for a new one; only that provider's storage answers through `save`, the
 * others stay in flight, so the dialog closes only when the save went to the right storage.
 */
function render(
    provider: RealtimeProvider,
    save: Save,
    config: RealtimeConfig | null = STORED_CONFIGS[provider]
): ComponentFixture<RealtimeConfigDialogComponent> {
    const storages: Record<RealtimeProvider, StorageFake> = {
        openai: { updateConfig: () => NEVER },
        elevenlabs: { updateConfig: () => NEVER },
        gemini: { updateConfig: () => NEVER },
    };
    storages[provider].updateConfig = save;
    const data: RealtimeConfigDialogData = { provider, config };

    TestBed.configureTestingModule({
        providers: [
            // The form asks the server for the models it offers.
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            {
                provide: DialogRef,
                useValue: createFakeDialogRef() as unknown as DialogRef,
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
        const dialogRef = TestBed.inject(DialogRef) as unknown as FakeDialogRef;

        dialogRef.backdropClick.next(new MouseEvent('click'));
        // Otherwise the CDK would close it on the backdrop by itself.
        expect(dialogRef.disableClose).toBe(true);
        expect(dialogRef.close).not.toHaveBeenCalled();

        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));

        expect(dialogRef.close).toHaveBeenCalledOnce();
    });
});

describe('RealtimeConfigDialogComponent review issues', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // jsdom does not scroll.
        Element.prototype.scrollIntoView = vi.fn();
    });
    afterEach(() => {
        vi.unstubAllGlobals();
        delete (Element.prototype as Partial<Element>).scrollIntoView;
    });

    type Fixture = ComponentFixture<RealtimeConfigDialogComponent>;

    function host(fixture: Fixture): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function click(fixture: Fixture, element: HTMLElement): void {
        element.click();
        fixture.detectChanges();
    }

    function answerModels(fixture: Fixture, answer: 'loaded' | 'failed'): void {
        const request = TestBed.inject(HttpTestingController).expectOne('/api/realtime-models/');
        if (answer === 'failed') request.flush(null, { status: 500, statusText: 'Server Error' });
        else request.flush(MODELS);
        fixture.detectChanges();
    }

    function panel(fixture: Fixture): HTMLElement | null {
        return host(fixture).querySelector('app-issues-panel');
    }

    function showIssuesButton(fixture: Fixture): HTMLButtonElement | undefined {
        return Array.from(host(fixture).querySelectorAll('button')).find((button) =>
            button.textContent!.includes('Show Issues')
        );
    }

    /** The issues the panel lists, as "title: message"; none while it is closed. */
    function issues(fixture: Fixture): string[] {
        const text = (item: Element, part: string): string =>
            item.querySelector(`.issues-panel__${part}`)?.textContent!.trim() ?? '';
        return Array.from(
            host(fixture).querySelectorAll('.issues-panel__item'),
            (item) => `${text(item, 'title')}: ${text(item, 'message')}`
        );
    }

    /** The "not available" and "could not be loaded" notes under the fields. */
    function notes(fixture: Fixture): number {
        return host(fixture).querySelectorAll('app-warning-note').length;
    }

    function selectTrigger(fixture: Fixture, field: string): HTMLButtonElement {
        return host(fixture).querySelector<HTMLButtonElement>(
            `app-select[formcontrolname="${field}"] [data-test="select-trigger"]`
        )!;
    }

    function type(fixture: Fixture, field: string, value: string): void {
        const input = host(fixture).querySelector<HTMLInputElement>(
            `app-custom-input[formcontrolname="${field}"] input`
        )!;
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    it.each([
        { kind: 'a config that needs review', config: STALE_CONFIG, open: true },
        { kind: 'a config that does not', config: OPENAI_CONFIG, open: false },
        { kind: 'a new config', config: null, open: false },
    ])('opens with the issues panel open only for a config that needs review: $kind', ({ config, open }) => {
        const fixture = render('openai', () => NEVER, config);

        expect(panel(fixture) !== null).toBe(open);
        answerModels(fixture, 'loaded');
        expect(panel(fixture) !== null).toBe(open);
        if (open) expect(showIssuesButton(fixture)).toBeDefined();
    });

    it('lists each unavailable model as an issue that leads to its field', () => {
        const fixture = render('openai', () => NEVER, STALE_CONFIG);
        answerModels(fixture, 'loaded');

        expect(issues(fixture)).toEqual([
            "Configuration needs review: Voice model 'gpt-realtime-0' is not available.",
            "Configuration needs review: Transcription model 'whisper-0' is not available.",
        ]);
        const [voice, transcription] = Array.from(
            panel(fixture)!.querySelectorAll<HTMLButtonElement>('.issues-panel__card--interactive')
        );
        click(fixture, voice);
        expect(document.activeElement).toBe(selectTrigger(fixture, 'model_name'));
        click(fixture, transcription);
        expect(document.activeElement).toBe(selectTrigger(fixture, 'transcription_model_name'));
    });

    it('drops the note and the issue of a model once it is replaced or the config gets its own server', () => {
        const fixture = render('openai', () => NEVER, STALE_CONFIG);
        answerModels(fixture, 'loaded');
        expect(notes(fixture)).toBe(2);

        click(fixture, selectTrigger(fixture, 'model_name'));
        click(
            fixture,
            Array.from(
                TestBed.inject(OverlayContainer)
                    .getContainerElement()
                    .querySelectorAll<HTMLButtonElement>('[data-test="select-option"]')
            ).find((option) => option.textContent!.trim() === 'gpt-realtime-1.5')!
        );

        expect(notes(fixture)).toBe(1);
        expect(issues(fixture)).toEqual([
            "Configuration needs review: Transcription model 'whisper-0' is not available.",
        ]);

        type(fixture, 'base_url', 'http://localhost:9000/v1');

        expect(notes(fixture)).toBe(0);
        expect(panel(fixture)).toBeNull();
        expect(showIssuesButton(fixture)).toBeUndefined();
    });

    it('keeps the panel the user closed closed when a field changes', () => {
        const fixture = render('openai', () => NEVER, STALE_CONFIG);
        answerModels(fixture, 'loaded');
        click(fixture, panel(fixture)!.querySelector<HTMLButtonElement>('button[aria-label="Close issues"]')!);
        expect(panel(fixture)).toBeNull();

        type(fixture, 'custom_name', '');

        expect(panel(fixture)).toBeNull();
        expect(showIssuesButton(fixture)).toBeDefined();
    });

    it('lists the stored reasons when the models fail to load, and still saves', () => {
        const fixture = render('openai', () => of(STALE_CONFIG), STALE_CONFIG);
        answerModels(fixture, 'failed');

        const listed = issues(fixture).join(' ');
        for (const reason of STALE_CONFIG.review_reasons) expect(listed).toContain(reason);

        submit(fixture);

        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });
});
