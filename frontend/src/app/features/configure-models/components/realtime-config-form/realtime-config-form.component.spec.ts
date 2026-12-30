import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { OpenAIRealtimeConfig } from '@shared/models';
import { SecretsApiService } from '@shared/services';
import { of } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { RealtimeConfig, RealtimeConfigFormComponent, RealtimeProvider } from './realtime-config-form.component';

// Saved fields left empty come back as null. An empty transcription model means the voice service's default.
const OPENAI_CONFIG: OpenAIRealtimeConfig = {
    id: 11,
    custom_name: 'Support line',
    api_key_secret_id: 4,
    model_name: 'gpt-realtime-mini',
    base_url: null,
    transcription_model_name: null,
    transcription_api_key_secret_id: null,
    voice_recognition_prompt: 'Product names: EpicStaff',
    created_at: '2026-05-01T10:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
    needs_review: false,
    review_reasons: [],
};

// Not today's real models, so the form can only know them from the server.
const MODELS = {
    openai: {
        models: [
            { name: 'gpt-realtime-mini', shutdown_date: '2027-01-20' },
            { name: 'gpt-realtime-9', shutdown_date: null },
        ],
        default_model: 'gpt-realtime-9',
        transcription_models: [
            { name: 'whisper-8', shutdown_date: null },
            { name: 'whisper-9', shutdown_date: null },
        ],
        default_transcription_model: 'whisper-9',
    },
    elevenlabs: {
        models: [
            { name: 'eleven_v8', shutdown_date: null },
            { name: 'eleven_v9', shutdown_date: null },
        ],
        default_model: 'eleven_v9',
    },
    gemini: {
        models: [
            { name: 'gemini-live-8', shutdown_date: null },
            { name: 'gemini-live-9', shutdown_date: null },
        ],
        default_model: 'gemini-live-9',
    },
};

type ModelsAnswer = 'loaded' | 'failed';

/** Renders the form; its request for the models is answered with `models`, or by `answerModels` when 'pending'. */
function render({
    config = null,
    provider = 'openai',
    models = 'loaded',
}: { config?: RealtimeConfig | null; provider?: RealtimeProvider; models?: ModelsAnswer | 'pending' } = {}): {
    fixture: ComponentFixture<RealtimeConfigFormComponent>;
    http: HttpTestingController;
    saved: ReturnType<typeof vi.fn>;
    answerModels: (answer: ModelsAnswer) => void;
} {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: SecretsApiService, useValue: { getSecrets: () => of([]), getBinnedSecrets: () => of([]) } },
        ],
    });
    const fixture = TestBed.createComponent(RealtimeConfigFormComponent);
    fixture.componentRef.setInput('config', config);
    fixture.componentRef.setInput('provider', provider);
    const saved = vi.fn();
    fixture.componentInstance.saved.subscribe(saved);
    fixture.detectChanges();
    const http = TestBed.inject(HttpTestingController);
    const modelsRequest = http.expectOne({ method: 'GET', url: '/api/realtime-models/' });
    const answerModels = (answer: ModelsAnswer): void => {
        if (answer === 'failed') modelsRequest.flush(null, { status: 500, statusText: 'Server Error' });
        else modelsRequest.flush(MODELS);
        fixture.detectChanges();
    };
    if (models !== 'pending') answerModels(models);
    return { fixture, http, saved, answerModels };
}

function host(fixture: ComponentFixture<RealtimeConfigFormComponent>): HTMLElement {
    return fixture.nativeElement as HTMLElement;
}

function type(fixture: ComponentFixture<RealtimeConfigFormComponent>, label: string, value: string): void {
    const field = Array.from(host(fixture).querySelectorAll('app-custom-input')).find((element) =>
        element.textContent!.includes(label)
    )!;
    const input = field.querySelector('input')!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

/** The trigger of the select labelled `label`; its text is the chosen value. */
function selectTrigger(fixture: ComponentFixture<RealtimeConfigFormComponent>, label: string): HTMLButtonElement {
    const select = Array.from(host(fixture).querySelectorAll('app-select')).find((element) =>
        element.textContent!.includes(label)
    );
    if (!select) throw new Error(`No select is labelled "${label}"`);
    return select.querySelector<HTMLButtonElement>('[data-test="select-trigger"]')!;
}

function chosen(fixture: ComponentFixture<RealtimeConfigFormComponent>, label: string): string {
    return selectTrigger(fixture, label).textContent!.trim();
}

/** The text of the messages the select is described by; null when none is linked to it. */
function describedBy(fixture: ComponentFixture<RealtimeConfigFormComponent>, label: string): string | null {
    const ids = selectTrigger(fixture, label).getAttribute('aria-describedby');
    if (ids === null) return null;
    return ids
        .split(' ')
        .map((id) => host(fixture).querySelector(`[id="${id}"]`)!.textContent!.trim())
        .join(' ');
}

/** Every validation message shown in the form. */
function shownErrors(fixture: ComponentFixture<RealtimeConfigFormComponent>): string {
    return Array.from(host(fixture).querySelectorAll('app-validation-errors'), (errors) => errors.textContent!.trim())
        .join(' ')
        .trim();
}

function overlay(): HTMLElement {
    return TestBed.inject(OverlayContainer).getContainerElement();
}

/** The names the select offers; opens and closes its panel. */
function options(fixture: ComponentFixture<RealtimeConfigFormComponent>, label: string): string[] {
    selectTrigger(fixture, label).click();
    fixture.detectChanges();
    const names = Array.from(overlay().querySelectorAll('[data-test="select-option"] .selector__text'), (option) =>
        option.textContent!.trim()
    );
    selectTrigger(fixture, label).click();
    fixture.detectChanges();
    return names;
}

/** Types `name` in the select's search, where it has one, and presses Enter. */
function typeInSelect(fixture: ComponentFixture<RealtimeConfigFormComponent>, label: string, name: string): void {
    selectTrigger(fixture, label).click();
    fixture.detectChanges();
    const search = overlay().querySelector<HTMLInputElement>('[data-test="select-search-input"]');
    if (search) {
        search.value = name;
        search.dispatchEvent(new Event('input'));
        search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        fixture.detectChanges();
    }
    // Enter closes the panel only when it took the name.
    if (overlay().querySelector('.selector__dropdown')) selectTrigger(fixture, label).click();
    fixture.detectChanges();
}

function providerButton(fixture: ComponentFixture<RealtimeConfigFormComponent>, label: string): HTMLButtonElement {
    return Array.from(host(fixture).querySelectorAll<HTMLButtonElement>('.provider-btn')).find(
        (button) => button.textContent!.trim() === label
    )!;
}

/** jsdom has no ResizeObserver, which the overflow tooltips rendered here (as in app-select) need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('RealtimeConfigFormComponent', () => {
    it('creates a config for the chosen provider with the default model the server names', () => {
        const { fixture, http, saved } = render();
        providerButton(fixture, 'Gemini').click();
        fixture.detectChanges();
        type(fixture, 'Configuration Name', 'Gemini line');

        fixture.componentInstance.submit();
        const request = http.expectOne({ method: 'POST', url: '/api/gemini-realtime-configs/' });
        request.flush({ id: 30, ...request.request.body });

        expect(request.request.body).toEqual({
            custom_name: 'Gemini line',
            api_key_secret_id: null,
            model_name: 'gemini-live-9',
            voice_recognition_prompt: '',
        });
        expect(saved).toHaveBeenCalledOnce();
    });

    it('sends nothing while the configuration name is empty', () => {
        const { fixture, http, saved } = render({ provider: 'elevenlabs' });

        fixture.componentInstance.submit();

        http.expectNone((request) => request.method !== 'GET');
        expect(saved).not.toHaveBeenCalled();
    });

    it('updates an edited config, keeping an empty transcription model empty', () => {
        const { fixture, http, saved } = render({ config: OPENAI_CONFIG, provider: 'openai' });
        type(fixture, 'Configuration Name', 'Support line EU');

        fixture.componentInstance.submit();
        const request = http.expectOne({ method: 'PUT', url: '/api/openai-realtime-configs/11/' });
        request.flush({ ...OPENAI_CONFIG, ...request.request.body });

        expect(request.request.body).toEqual({
            id: 11,
            custom_name: 'Support line EU',
            api_key_secret_id: 4,
            model_name: 'gpt-realtime-mini',
            base_url: '',
            transcription_model_name: null,
            transcription_api_key_secret_id: null,
            voice_recognition_prompt: 'Product names: EpicStaff',
        });
        expect(saved).toHaveBeenCalledOnce();
    });

    it.each([
        { stored: null, name: 'null' },
        { stored: '', name: 'blank' },
    ])('shows a stored empty transcription model as the service default and saves it as null: $name', ({ stored }) => {
        const { fixture, http, answerModels } = render({
            config: { ...OPENAI_CONFIG, transcription_model_name: stored },
            models: 'pending',
        });
        expect(chosen(fixture, 'Transcription Model')).toBe('Service default');

        answerModels('loaded');

        expect(chosen(fixture, 'Transcription Model')).toBe('Service default');
        fixture.componentInstance.submit();
        const request = http.expectOne({ method: 'PUT', url: '/api/openai-realtime-configs/11/' });
        expect(request.request.body.transcription_model_name).toBeNull();
    });

    it('sends no transcription model for a new config switched to the service default', () => {
        const { fixture, http } = render();
        type(fixture, 'Configuration Name', 'Default listener');
        expect(chosen(fixture, 'Transcription Model')).toBe('whisper-9');

        selectTrigger(fixture, 'Transcription Model').click();
        fixture.detectChanges();
        Array.from(overlay().querySelectorAll('button'))
            .find((button) => button.textContent!.trim() === 'Service default')!
            .click();
        fixture.detectChanges();

        expect(chosen(fixture, 'Transcription Model')).toBe('Service default');
        fixture.componentInstance.submit();
        const request = http.expectOne({ method: 'POST', url: '/api/openai-realtime-configs/' });
        expect(request.request.body.transcription_model_name).toBeNull();
    });

    it('keeps the provider of an edited config fixed', () => {
        const { fixture } = render({ config: OPENAI_CONFIG, provider: 'openai' });

        expect(providerButton(fixture, 'OpenAI').disabled).toBe(false);
        expect(providerButton(fixture, 'ElevenLabs').disabled).toBe(true);
        expect(providerButton(fixture, 'Gemini').disabled).toBe(true);
    });

    it.each<{ provider: RealtimeProvider; label: string; offered: string[]; preselected: string }>([
        {
            provider: 'openai',
            label: 'Model Name',
            offered: ['gpt-realtime-mini', 'gpt-realtime-9'],
            preselected: 'gpt-realtime-9',
        },
        {
            provider: 'openai',
            label: 'Transcription Model',
            offered: ['whisper-8', 'whisper-9'],
            preselected: 'whisper-9',
        },
        {
            provider: 'elevenlabs',
            label: 'Model Name',
            offered: ['eleven_v8', 'eleven_v9'],
            preselected: 'eleven_v9',
        },
        {
            provider: 'gemini',
            label: 'Model Name',
            offered: ['gemini-live-8', 'gemini-live-9'],
            preselected: 'gemini-live-9',
        },
    ])(
        "offers the server's models with its default chosen: $provider, $label",
        ({ provider, label, offered, preselected }) => {
            const { fixture } = render({ provider });

            expect(chosen(fixture, label)).toBe(preselected);
            expect(options(fixture, label)).toEqual(offered);
        }
    );

    it('takes typed model names only for a config with its own Base URL', () => {
        const { fixture, http } = render();
        type(fixture, 'Configuration Name', 'Own server');

        typeInSelect(fixture, 'Model Name', 'local-voice');
        typeInSelect(fixture, 'Transcription Model', 'local-whisper');
        expect(chosen(fixture, 'Model Name')).toBe('gpt-realtime-9');
        expect(chosen(fixture, 'Transcription Model')).toBe('whisper-9');

        type(fixture, 'Base URL', 'http://localhost:9000/v1');
        typeInSelect(fixture, 'Model Name', 'local-voice');
        typeInSelect(fixture, 'Transcription Model', 'local-whisper');
        fixture.componentInstance.submit();

        const request = http.expectOne({ method: 'POST', url: '/api/openai-realtime-configs/' });
        expect(request.request.body).toMatchObject({
            base_url: 'http://localhost:9000/v1',
            model_name: 'local-voice',
            transcription_model_name: 'local-whisper',
        });
    });

    it('keeps a typed model name chosen, and sends it, after the Base URL is cleared', () => {
        const { fixture, http } = render();
        type(fixture, 'Configuration Name', 'Own server');
        type(fixture, 'Base URL', 'http://localhost:9000/v1');
        typeInSelect(fixture, 'Model Name', 'local-voice');

        type(fixture, 'Base URL', '');

        expect(chosen(fixture, 'Model Name')).toBe('local-voice');
        fixture.componentInstance.submit();
        const request = http.expectOne({ method: 'POST', url: '/api/openai-realtime-configs/' });
        expect(request.request.body).toMatchObject({ base_url: '', model_name: 'local-voice' });
    });

    it('fills only the models still empty when the list arrives late, each provider with its own default', () => {
        const { fixture, answerModels } = render({ models: 'pending' });
        type(fixture, 'Base URL', 'http://localhost:9000/v1');
        typeInSelect(fixture, 'Model Name', 'local-voice');
        providerButton(fixture, 'Gemini').click();
        fixture.detectChanges();

        answerModels('loaded');

        expect(chosen(fixture, 'Model Name')).toBe('gemini-live-9');
        providerButton(fixture, 'OpenAI').click();
        fixture.detectChanges();
        expect(chosen(fixture, 'Model Name')).toBe('local-voice');
        expect(chosen(fixture, 'Transcription Model')).toBe('whisper-9');
    });

    it('saves nothing before the list arrives and blames the missing model on the user only after it failed', () => {
        const { fixture, http, answerModels } = render({ models: 'pending' });
        type(fixture, 'Configuration Name', 'Early bird');

        fixture.componentInstance.submit();
        fixture.detectChanges();

        http.expectNone((request) => request.method !== 'GET');
        expect(selectTrigger(fixture, 'Model Name').querySelector('.selector__spinner')).not.toBeNull();
        expect(shownErrors(fixture)).toBe('');
        expect(fixture.componentInstance.issues()).toEqual([]);

        answerModels('failed');

        expect(selectTrigger(fixture, 'Model Name').querySelector('.selector__spinner')).toBeNull();
        expect(shownErrors(fixture)).not.toBe('');
        expect(fixture.componentInstance.issues().map((issue) => issue.path)).toEqual(['model_name']);
    });

    it('describes each model select as unavailable only while its model is', () => {
        const { fixture } = render({
            config: { ...OPENAI_CONFIG, model_name: 'gpt-realtime-0', transcription_model_name: 'whisper-0' },
        });

        expect(describedBy(fixture, 'Model Name')).toContain('not available');
        expect(describedBy(fixture, 'Transcription Model')).toContain('not available');

        // The config's own server may serve them.
        type(fixture, 'Base URL', 'http://localhost:9000/v1');

        expect(describedBy(fixture, 'Model Name')).toBeNull();
        expect(describedBy(fixture, 'Transcription Model')).toBeNull();
    });

    it('keeps the stored models that are not offered any more chosen, and saves them unchanged', () => {
        const { fixture, http } = render({
            config: { ...OPENAI_CONFIG, model_name: 'gpt-realtime-0', transcription_model_name: 'whisper-0' },
        });

        expect(chosen(fixture, 'Model Name')).toBe('gpt-realtime-0');
        expect(chosen(fixture, 'Transcription Model')).toBe('whisper-0');

        fixture.componentInstance.submit();

        const request = http.expectOne({ method: 'PUT', url: '/api/openai-realtime-configs/11/' });
        expect(request.request.body).toMatchObject({
            model_name: 'gpt-realtime-0',
            transcription_model_name: 'whisper-0',
        });
    });

    it('says that the models could not be loaded and still saves an existing config', () => {
        const { fixture, http } = render({ config: OPENAI_CONFIG, models: 'failed' });

        expect(describedBy(fixture, 'Model Name')).toContain('could not be loaded');
        expect(describedBy(fixture, 'Transcription Model')).toContain('could not be loaded');

        type(fixture, 'Configuration Name', 'Support line EU');
        fixture.componentInstance.submit();

        const body = http.expectOne({ method: 'PUT', url: '/api/openai-realtime-configs/11/' }).request.body;
        expect(body).toMatchObject({ custom_name: 'Support line EU', model_name: 'gpt-realtime-mini' });
        // None is stored, and the server refuses an empty name.
        expect(body.transcription_model_name).toBeNull();
    });
});
