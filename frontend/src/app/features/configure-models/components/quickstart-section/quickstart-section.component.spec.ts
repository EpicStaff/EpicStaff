import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { GetDefaultModelsResponse } from '@shared/models';
import {
    DefaultModelsStorageService,
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    LlmProvidersStorageService,
} from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { GetQuickstartResponse } from '../../models/quickstart.model';
import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import { QuickstartSectionComponent } from './quickstart-section.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const NO_QUICKSTART: GetQuickstartResponse = { supported_providers: ['openai'], last_config: null, is_synced: false };
const EXISTING_QUICKSTART: GetQuickstartResponse = {
    ...NO_QUICKSTART,
    last_config: { config_name: 'openai quickstart' } as GetQuickstartResponse['last_config'],
    is_synced: false,
};
const SYNCED_QUICKSTART: GetQuickstartResponse = { ...EXISTING_QUICKSTART, is_synced: true };

/** The default models the server answers an apply with. */
const APPLIED_DEFAULTS: GetDefaultModelsResponse = {
    id: 1,
    agent_llm_config: 11,
    flow_assistant_llm_config: 11,
    cdt_llm_config: 11,
    embedding_config: 12,
};

const SERVER_ERROR = { status: 500, statusText: 'Server Error' };

const SYNC_STATE_ANSWERS = {
    synced: (request: TestRequest): void => request.flush(SYNCED_QUICKSTART),
    notSynced: (request: TestRequest): void => request.flush(EXISTING_QUICKSTART),
    unreadable: (request: TestRequest): void => request.flush('boom', SERVER_ERROR),
};

describe('QuickstartSectionComponent activation', () => {
    let backend: HttpTestingController;
    let toast: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        vi.unstubAllGlobals();
        // The names of binned configs, which only the last test is about.
        backend.match((request) => request.url.endsWith('/recycle-bin/'));
        backend.verify();
    });

    /**
     * Renders the section against the real quickstart API and default models cache; answers its status request.
     * With `isRealtimeEnabled` set, the voice config caches are the real ones too, so their reads reach the backend.
     */
    function render(
        status: GetQuickstartResponse,
        isRealtimeEnabled?: boolean
    ): ComponentFixture<QuickstartSectionComponent> {
        toast = { success: vi.fn(), error: vi.fn() };
        const configStorage = { getAllConfigs: () => of([]) };
        const voiceConfigStorages =
            isRealtimeEnabled === undefined
                ? [
                      { provide: OpenAIRealtimeConfigStorageService, useValue: configStorage },
                      { provide: GeminiRealtimeConfigStorageService, useValue: configStorage },
                      { provide: ElevenLabsRealtimeConfigStorageService, useValue: configStorage },
                  ]
                : [];
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: ConfigService,
                    useValue: { apiUrl: '/api/', isRealtimeEnabled: isRealtimeEnabled ?? false },
                },
                {
                    provide: LlmProvidersStorageService,
                    useValue: { getProvidersByType: () => of([{ id: 1, name: 'openai' }]) },
                },
                { provide: LlmConfigStorageService, useValue: configStorage },
                { provide: EmbeddingConfigStorageService, useValue: configStorage },
                ...voiceConfigStorages,
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
                { provide: PermissionsService, useValue: { canApplyQuickstart: () => true } },
                { provide: ToastService, useValue: toast },
            ],
        });
        backend = TestBed.inject(HttpTestingController);
        const fixture = TestBed.createComponent(QuickstartSectionComponent);
        fixture.detectChanges();
        backend.expectOne({ method: 'GET', url: '/api/quickstart/' }).flush(status);
        fixture.detectChanges();
        return fixture;
    }

    function activate(fixture: ComponentFixture<QuickstartSectionComponent>): void {
        fixture.componentInstance.quickStartForm.setValue({ apiKey: 'sk-test', provider: 'openai' });
        fixture.componentInstance.onQuickStart();
        fixture.detectChanges();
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
            initial: NO_QUICKSTART,
            syncState: 'every default uses it',
            answer: SYNC_STATE_ANSWERS.synced,
            card: 'activated',
            tour: 'activated',
            success: 'Quickstart created successfully.',
        },
        {
            before: 'no quickstart yet',
            initial: NO_QUICKSTART,
            syncState: 'some defaults use other configs',
            answer: SYNC_STATE_ANSWERS.notSynced,
            card: 'updated',
            tour: 'updated',
            success: 'Quickstart created successfully.',
        },
        {
            before: 'no quickstart yet',
            initial: NO_QUICKSTART,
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
            const fixture = render(initial);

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
            expect(TestBed.inject(DefaultModelsStorageService).defaultModels()).toEqual(APPLIED_DEFAULTS);
        }
    );

    it.each([
        {
            failing: 'create',
            initial: SYNCED_QUICKSTART,
            card: 'synced',
            run: (): void => {
                backend.expectOne({ method: 'POST', url: '/api/quickstart/' }).flush('boom', SERVER_ERROR);
            },
        },
        {
            failing: 'apply',
            initial: NO_QUICKSTART,
            card: 'updated',
            run: (): void => {
                backend.expectOne({ method: 'POST', url: '/api/quickstart/' }).flush({});
                backend.expectOne({ method: 'POST', url: '/api/quickstart/apply/' }).flush('boom', SERVER_ERROR);
            },
        },
        {
            failing: 'apply',
            initial: SYNCED_QUICKSTART,
            card: 'updated',
            run: (): void => {
                backend.expectOne({ method: 'POST', url: '/api/quickstart/' }).flush({});
                backend.expectOne({ method: 'POST', url: '/api/quickstart/apply/' }).flush('boom', SERVER_ERROR);
            },
        },
    ])(
        'after a failed $failing it shows the $card card, reads the default models again and reports it',
        ({ initial, card, run }) => {
            const fixture = render(initial);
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
        const fixture = render(EXISTING_QUICKSTART);
        const action = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(
            '[data-test="quickstart-result-action-button"]'
        )!;
        expect(action.textContent!.trim()).toBe('Update default models');

        action.click();

        const apply = backend.expectOne({ method: 'POST', url: '/api/quickstart/apply/' });
        expect(apply.request.body).toEqual({ overwrite: true });
        apply.flush({});
    });

    it.each([
        {
            voice: 'off',
            isRealtimeEnabled: false,
            configReads: ['/api/embedding-configs/recycle-bin/', '/api/llm-configs/recycle-bin/'],
        },
        {
            voice: 'on',
            isRealtimeEnabled: true,
            configReads: [
                '/api/elevenlabs-realtime-configs/',
                '/api/elevenlabs-realtime-configs/recycle-bin/',
                '/api/embedding-configs/recycle-bin/',
                '/api/gemini-realtime-configs/',
                '/api/gemini-realtime-configs/recycle-bin/',
                '/api/llm-configs/recycle-bin/',
                '/api/openai-realtime-configs/',
                '/api/openai-realtime-configs/recycle-bin/',
            ],
        },
    ])(
        'after an activation reads the binned configs again, and with voice $voice only what voice allows',
        ({ isRealtimeEnabled, configReads }) => {
            const fixture = render(NO_QUICKSTART, isRealtimeEnabled);

            activate(fixture);
            backend.expectOne({ method: 'POST', url: '/api/quickstart/' }).flush({});
            backend.expectOne({ method: 'POST', url: '/api/quickstart/apply/' }).flush(APPLIED_DEFAULTS);
            backend.expectOne({ method: 'GET', url: '/api/quickstart/' }).flush(SYNCED_QUICKSTART);

            const reads = backend.match((request) => request.url.includes('-configs/'));
            expect(reads.map((request) => request.request.url).sort()).toEqual(configReads);
            reads.forEach((request) => request.flush({ results: [] }));
        }
    );
});
