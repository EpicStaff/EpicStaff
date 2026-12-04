import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import {
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    RealtimeConfigStorageService,
    TranscriptionConfigStorageService,
} from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { GetDefaultModelsResponse } from '../../models/default-models.model';
import { DefaultLlmsSectionComponent } from './default-llms-section.component';

const DEFAULT_MODELS_URL = '/api/default-models/';

const NO_DEFAULTS: GetDefaultModelsResponse = {
    id: 1,
    agent_llm_config: null,
    agent_fcm_llm_config: null,
    flow_assistant_llm_config: null,
    cdt_llm_config: null,
    embedding_config: null,
    voice_llm_config: null,
    transcription_llm_config: null,
};

// An LLM config and an embedding config share an id; the card's config type decides which list it offers.
const LLM_CONFIG = { id: 7, custom_name: 'gpt-4.1-chat' };
const EMBEDDING_CONFIG = { id: 7, custom_name: 'text-embedding-3' };

// The select's overflow tooltips observe their size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function configStorage(configs: { id: number; custom_name: string }[]): object {
    return { configs: signal(configs), getAllConfigs: () => of(configs) };
}

describe('DefaultLlmsSectionComponent', () => {
    let fixture: ComponentFixture<DefaultLlmsSectionComponent>;
    let element: HTMLElement;
    let backend: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: LlmConfigStorageService, useValue: configStorage([LLM_CONFIG]) },
                { provide: EmbeddingConfigStorageService, useValue: configStorage([EMBEDDING_CONFIG]) },
                { provide: RealtimeConfigStorageService, useValue: configStorage([]) },
                { provide: TranscriptionConfigStorageService, useValue: configStorage([]) },
                { provide: PermissionsService, useValue: { can: () => true } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });
        backend = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(DefaultLlmsSectionComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        backend.expectOne({ method: 'GET', url: DEFAULT_MODELS_URL }).flush(NO_DEFAULTS);
        fixture.detectChanges();
    });

    afterEach(() => {
        backend.verify();
        vi.unstubAllGlobals();
    });

    function texts(selector: string, root: Element = element): string[] {
        return Array.from(root.querySelectorAll(selector), (node) => node.textContent!.trim());
    }

    function card(title: string): HTMLElement {
        return Array.from(element.querySelectorAll<HTMLElement>('.default-llms-card')).find(
            (candidate) => candidate.querySelector('.default-llms-card__title')!.textContent!.trim() === title
        )!;
    }

    function openSelect(title: string): HTMLElement {
        card(title).querySelector<HTMLButtonElement>('[data-test="select-trigger"]')!.click();
        fixture.detectChanges();
        return TestBed.inject(OverlayContainer).getContainerElement();
    }

    it('shows the five default roles in one ungrouped list, without the voice ones', () => {
        expect(texts('.default-llms-card__title')).toEqual([
            'Agent LLM',
            'Agent Function Calling LLM',
            'Flow Assistant LLM',
            'Classification Decision Table LLM',
            'Embedding Model',
        ]);
        for (const groupTitle of ['For Agents', 'For Flows', 'For Knowledge']) {
            expect(element.textContent).not.toContain(groupTitle);
        }
    });

    it.each([
        { title: 'Flow Assistant LLM', option: 'gpt-4.1-chat', field: 'flow_assistant_llm_config' },
        { title: 'Classification Decision Table LLM', option: 'gpt-4.1-chat', field: 'cdt_llm_config' },
        { title: 'Embedding Model', option: 'text-embedding-3', field: 'embedding_config' },
    ])('offers the $title configs and saves the pick as $field', ({ title, option, field }) => {
        const panel = openSelect(title);
        expect(texts('[data-test="select-option"]', panel)).toEqual([option]);

        panel.querySelector<HTMLButtonElement>('[data-test="select-option"]')!.click();

        const save = backend.expectOne({ method: 'PUT', url: DEFAULT_MODELS_URL });
        expect(save.request.body).toEqual({ [field]: 7 });
        save.flush({ ...NO_DEFAULTS, [field]: 7 });
        fixture.detectChanges();
        expect(card(title).classList).toContain('default-llms-card--active');
    });
});
