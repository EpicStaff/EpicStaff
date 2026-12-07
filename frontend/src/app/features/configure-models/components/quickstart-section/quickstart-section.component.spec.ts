import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { EnvironmentProviders, Provider } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { GetDefaultModelsResponse } from '@shared/models';
import {
    DefaultModelsStorageService,
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    LlmProvidersStorageService,
    RealtimeConfigStorageService,
    TranscriptionConfigStorageService,
} from '@shared/services';
import { NEVER, Observable, of, throwError } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { GetQuickstartResponse } from '../../models/quickstart.model';
import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import { QuickstartService } from '../../services/quickstart.service';
import { QuickstartSectionComponent } from './quickstart-section.component';

const STATUS: GetQuickstartResponse = { supported_providers: ['openai'], last_config: null, is_synced: false };

/** How the quickstart endpoint itself refuses: not the usual envelope, the reason sits in `error`. */
const CUSTOM_MODEL_REFUSAL = new HttpErrorResponse({
    status: 400,
    error: {
        detail: 'Error quickstart',
        error:
            'The organization\'s custom model "gpt-4o" sends requests to a custom URL, so quickstart will not ' +
            'attach a key to it.',
    },
});

/** The 400 the backend sends when the quickstart would reuse a secret the caller may not use. */
const SECRET_USE_REFUSAL = new HttpErrorResponse({
    status: 400,
    error: {
        status_code: 400,
        code: 'invalid',
        message:
            'api_key_secret_id: Changing the secrets referenced here requires the "Use" permission on Secrets. ' +
            'The existing selection was left unchanged. Ask an organization admin to grant it.',
    },
});

const SERVER_ERROR = new HttpErrorResponse({
    status: 500,
    error: { status_code: 500, code: 'Exception', message: 'Unpredictable error' },
});

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

type QuickstartCall = () => Observable<unknown>;

interface Rendered {
    fixture: ComponentFixture<QuickstartSectionComponent>;
    toastError: ReturnType<typeof vi.fn>;
}

interface ToastFake {
    success: ReturnType<typeof vi.fn>;
    error: ReturnType<typeof vi.fn>;
}

/** Everything the section needs but the quickstart API; `toast` receives the toasts. */
function sectionProviders(toast: ToastFake): (Provider | EnvironmentProviders)[] {
    const configStorage = { getAllConfigs: () => of([]) };
    return [
        provideRouter([]),
        {
            provide: LlmProvidersStorageService,
            useValue: { getProvidersByType: () => of([{ id: 1, name: 'openai' }]) },
        },
        { provide: LlmConfigStorageService, useValue: configStorage },
        { provide: EmbeddingConfigStorageService, useValue: configStorage },
        { provide: RealtimeConfigStorageService, useValue: configStorage },
        { provide: TranscriptionConfigStorageService, useValue: configStorage },
        { provide: OpenAIRealtimeConfigStorageService, useValue: configStorage },
        { provide: GeminiRealtimeConfigStorageService, useValue: configStorage },
        { provide: ElevenLabsRealtimeConfigStorageService, useValue: configStorage },
        {
            provide: DefaultModelsStorageService,
            useValue: { markDefaultModelsOutdated: vi.fn(), updateModelsInStorage: vi.fn() },
        },
        { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
        { provide: PermissionsService, useValue: { canApplyQuickstart: () => true } },
        { provide: ToastService, useValue: toast },
    ];
}

/** Renders the section; a quickstart call not given here stays in flight. */
function render(
    createQuickstart: QuickstartCall = () => NEVER,
    applyQuickstart: QuickstartCall = () => NEVER
): Rendered {
    const toastError = vi.fn();
    TestBed.configureTestingModule({
        providers: [
            ...sectionProviders({ success: vi.fn(), error: toastError }),
            {
                provide: QuickstartService,
                useValue: { getQuickstart: () => of(STATUS), createQuickstart, applyQuickstart },
            },
        ],
    });
    const fixture = TestBed.createComponent(QuickstartSectionComponent);
    fixture.detectChanges();
    return { fixture, toastError };
}

function activate(fixture: ComponentFixture<QuickstartSectionComponent>): void {
    fixture.componentInstance.quickStartForm.setValue({ apiKey: 'sk-test', provider: 'openai' });
    fixture.componentInstance.onQuickStart();
    fixture.detectChanges();
}

function updateDefaults(fixture: ComponentFixture<QuickstartSectionComponent>): void {
    fixture.componentInstance.onUpdateDefaults();
    fixture.detectChanges();
}

function bannerText(fixture: ComponentFixture<QuickstartSectionComponent>): string {
    const banner = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('app-error-banner');
    return banner && !banner.hidden ? (banner.textContent ?? '').trim() : '';
}

describe('QuickstartSectionComponent errors', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it("shows the quickstart's own refusal in the banner", () => {
        const { fixture, toastError } = render(() => throwError(() => CUSTOM_MODEL_REFUSAL));

        activate(fixture);

        expect(bannerText(fixture)).toBe(
            'The organization\'s custom model "gpt-4o" sends requests to a custom URL, so quickstart will not ' +
                'attach a key to it.'
        );
        expect(toastError).not.toHaveBeenCalled();
    });

    it('shows a secret Use refusal in the banner, with the field label in words', () => {
        const { fixture } = render(() => throwError(() => SECRET_USE_REFUSAL));

        activate(fixture);

        expect(bannerText(fixture)).toBe(
            'API key secret: Changing the secrets referenced here requires the "Use" permission on Secrets. ' +
                'The existing selection was left unchanged. Ask an organization admin to grant it.'
        );
    });

    it('clears the banner when Activate is pressed again', () => {
        const createQuickstart = vi
            .fn<QuickstartCall>()
            .mockReturnValueOnce(throwError(() => CUSTOM_MODEL_REFUSAL))
            .mockReturnValueOnce(NEVER);
        const { fixture } = render(createQuickstart);
        activate(fixture);
        expect(bannerText(fixture)).not.toBe('');

        activate(fixture);

        expect(bannerText(fixture)).toBe('');
    });

    it('keeps the generic toast when Activate hits a server error', () => {
        const { fixture, toastError } = render(() => throwError(() => SERVER_ERROR));

        activate(fixture);

        expect(toastError).toHaveBeenCalledWith('Failed to create/apply quickstart.');
        expect(bannerText(fixture)).toBe('');
    });

    it('shows a refused update of the default models in the banner', () => {
        const { fixture } = render(undefined, () => throwError(() => SECRET_USE_REFUSAL));

        updateDefaults(fixture);

        expect(bannerText(fixture)).toContain('API key secret: Changing the secrets referenced here');
    });

    it('reports a server error while updating the default models in a toast', () => {
        const { fixture, toastError } = render(undefined, () => throwError(() => SERVER_ERROR));

        updateDefaults(fixture);

        expect(toastError).toHaveBeenCalledWith('Failed to update default models.');
        expect(bannerText(fixture)).toBe('');
    });
});

describe('QuickstartSectionComponent activation against the backend', () => {
    let backend: HttpTestingController;
    let toast: ToastFake;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        vi.unstubAllGlobals();
        backend.verify();
    });

    /** The default models the server answers an apply with. */
    const APPLIED_DEFAULTS: GetDefaultModelsResponse = {
        id: 1,
        agent_llm_config: 11,
        flow_assistant_llm_config: 11,
        cdt_llm_config: 11,
        embedding_config: 12,
        voice_llm_config: null,
        transcription_llm_config: null,
    };

    const EXISTING_QUICKSTART: GetQuickstartResponse = {
        ...STATUS,
        last_config: { config_name: 'openai quickstart' } as GetQuickstartResponse['last_config'],
        is_synced: false,
    };
    const SYNCED_QUICKSTART: GetQuickstartResponse = { ...EXISTING_QUICKSTART, is_synced: true };

    const SYNC_STATE_ANSWERS = {
        synced: (request: TestRequest): void => request.flush(SYNCED_QUICKSTART),
        notSynced: (request: TestRequest): void => request.flush(EXISTING_QUICKSTART),
        unreadable: (request: TestRequest): void => request.flush('boom', { status: 500, statusText: 'Server Error' }),
    };

    /**
     * Renders the section against the real quickstart API and default models cache, answering its status request
     * with `status`.
     */
    function renderAgainstBackend(status: GetQuickstartResponse): ComponentFixture<QuickstartSectionComponent> {
        toast = { success: vi.fn(), error: vi.fn() };
        TestBed.configureTestingModule({
            providers: [
                ...sectionProviders(toast),
                DefaultModelsStorageService,
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        backend = TestBed.inject(HttpTestingController);
        const fixture = TestBed.createComponent(QuickstartSectionComponent);
        fixture.detectChanges();
        backend.expectOne({ method: 'GET', url: '/api/quickstart/' }).flush(status);
        fixture.detectChanges();
        return fixture;
    }

    function resultCard(fixture: ComponentFixture<QuickstartSectionComponent>): HTMLElement | null {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(
            '[data-test^="quickstart-result-card-"]'
        );
    }

    /** The card shown: 'activated', 'updated', 'synced', or null for none. */
    function resultCardStatus(fixture: ComponentFixture<QuickstartSectionComponent>): string | null {
        return resultCard(fixture)?.getAttribute('data-test')?.replace('quickstart-result-card-', '') ?? null;
    }

    /** The result status the Quick Start tour reads from the card; null when no activation succeeded this visit. */
    function tourStatus(fixture: ComponentFixture<QuickstartSectionComponent>): string | null {
        return resultCard(fixture)?.getAttribute('data-quickstart-status') ?? null;
    }

    it.each([
        {
            before: 'no quickstart yet',
            initial: STATUS,
            syncState: 'every default uses it',
            answer: SYNC_STATE_ANSWERS.synced,
            card: 'activated',
            tour: 'activated',
            success: 'Quickstart created successfully.',
        },
        {
            before: 'no quickstart yet',
            initial: STATUS,
            syncState: 'some defaults use other configs',
            answer: SYNC_STATE_ANSWERS.notSynced,
            card: 'updated',
            tour: 'updated',
            success: 'Quickstart created successfully.',
        },
        {
            before: 'no quickstart yet',
            initial: STATUS,
            syncState: 'the sync state cannot be read',
            answer: SYNC_STATE_ANSWERS.unreadable,
            card: 'updated',
            tour: 'updated',
            success: 'Quickstart created successfully.',
        },
        {
            before: 'an existing quickstart',
            initial: EXISTING_QUICKSTART,
            syncState: 'every default uses it',
            answer: SYNC_STATE_ANSWERS.synced,
            card: 'synced',
            tour: 'activated',
            success: 'Quickstart updated.',
        },
        {
            before: 'an existing quickstart',
            initial: SYNCED_QUICKSTART,
            syncState: 'some defaults use other configs',
            answer: SYNC_STATE_ANSWERS.notSynced,
            card: 'updated',
            tour: 'updated',
            success: 'Quickstart updated.',
        },
        {
            before: 'an existing quickstart',
            initial: SYNCED_QUICKSTART,
            syncState: 'the sync state cannot be read',
            answer: SYNC_STATE_ANSWERS.unreadable,
            card: 'updated',
            tour: 'updated',
            success: 'Quickstart updated.',
        },
    ])(
        'activating with $before fills only the empty defaults and shows the $card card when $syncState',
        ({ initial, answer, card, tour, success }) => {
            const fixture = renderAgainstBackend(initial);

            activate(fixture);
            backend.expectOne({ method: 'POST', url: '/api/quickstart/' }).flush({});
            const apply = backend.expectOne({ method: 'POST', url: '/api/quickstart/apply/' });
            expect(apply.request.body).toEqual({ overwrite: false });
            apply.flush(APPLIED_DEFAULTS);
            answer(backend.expectOne({ method: 'GET', url: '/api/quickstart/' }));
            fixture.detectChanges();

            expect(resultCardStatus(fixture)).toBe(card);
            expect(tourStatus(fixture)).toBe(tour);
            expect(toast.success).toHaveBeenCalledWith(success);
            expect(toast.error).not.toHaveBeenCalled();
            expect(bannerText(fixture)).toBe('');
            expect(TestBed.inject(DefaultModelsStorageService).defaultModels()).toEqual(APPLIED_DEFAULTS);
        }
    );

    it.each([
        {
            failing: 'create',
            initial: SYNCED_QUICKSTART,
            card: 'synced',
            run: (): void => {
                backend
                    .expectOne({ method: 'POST', url: '/api/quickstart/' })
                    .flush('boom', { status: 500, statusText: 'Server Error' });
            },
        },
        {
            failing: 'apply',
            initial: STATUS,
            card: 'updated',
            run: (): void => {
                backend.expectOne({ method: 'POST', url: '/api/quickstart/' }).flush({});
                backend
                    .expectOne({ method: 'POST', url: '/api/quickstart/apply/' })
                    .flush('boom', { status: 500, statusText: 'Server Error' });
            },
        },
        {
            failing: 'apply',
            initial: SYNCED_QUICKSTART,
            card: 'updated',
            run: (): void => {
                backend.expectOne({ method: 'POST', url: '/api/quickstart/' }).flush({});
                backend
                    .expectOne({ method: 'POST', url: '/api/quickstart/apply/' })
                    .flush('boom', { status: 500, statusText: 'Server Error' });
            },
        },
    ])(
        'after a failed $failing it shows the $card card, reads the default models again and reports it',
        ({ initial, card, run }) => {
            const fixture = renderAgainstBackend(initial);
            const defaultModels = TestBed.inject(DefaultModelsStorageService);
            defaultModels.updateModelsInStorage(APPLIED_DEFAULTS);

            activate(fixture);
            run();
            fixture.detectChanges();

            expect(resultCardStatus(fixture)).toBe(card);
            expect(tourStatus(fixture)).toBeNull();
            expect(defaultModels.isDefaultModelsLoaded()).toBe(false);
            expect(toast.error).toHaveBeenCalledWith('Failed to create/apply quickstart.');
            expect(toast.success).not.toHaveBeenCalled();
        }
    );

    it('replaces the assigned default models on Update default models', () => {
        const fixture = renderAgainstBackend(EXISTING_QUICKSTART);
        const action = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(
            '[data-test="quickstart-result-action-button"]'
        )!;
        expect(action.textContent!.trim()).toBe('Update default models');

        action.click();

        const apply = backend.expectOne({ method: 'POST', url: '/api/quickstart/apply/' });
        expect(apply.request.body).toEqual({ overwrite: true });
        apply.flush({});
    });
});
