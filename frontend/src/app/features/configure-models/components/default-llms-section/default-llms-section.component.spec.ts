import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ModelConfigDialogComponent } from '@shared/components';
import { ActionCode, GetDefaultModelsResponse } from '@shared/models';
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
import { DefaultLlmsSectionComponent } from './default-llms-section.component';

const DEFAULT_MODELS_URL = '/api/default-models/';

const NO_DEFAULTS: GetDefaultModelsResponse = {
    id: 1,
    agent_llm_config: null,
    flow_assistant_llm_config: null,
    cdt_llm_config: null,
    embedding_config: null,
    voice_llm_config: null,
    transcription_llm_config: null,
};

// An LLM config and an embedding config share an id; the card's config type decides which list it offers.
const LLM_CONFIG = { id: 7, custom_name: 'Chat assistant', model_name: 'gpt-4.1', provider: 'openai' };
const EMBEDDING_CONFIGS = [
    { id: 7, custom_name: 'Docs search', model_name: 'text-embedding-3-small', provider: 'openai' },
    { id: 8, custom_name: 'Local search', model_name: 'nomic-embed-text', provider: 'ollama' },
];

// The select's overflow tooltips observe their size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function configStorage(configs: object[]): object {
    return { configs: signal(configs), getAllConfigs: () => of(configs) };
}

describe('DefaultLlmsSectionComponent', () => {
    let fixture: ComponentFixture<DefaultLlmsSectionComponent>;
    let element: HTMLElement;
    let backend: HttpTestingController;
    let dialogOpen: ReturnType<typeof vi.fn>;

    /** Renders the section on `defaults`; `canUpdate` is the caller's LlmConfigs Update permission. */
    function render(defaults: GetDefaultModelsResponse = NO_DEFAULTS, canUpdate = true): void {
        dialogOpen = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: LlmConfigStorageService, useValue: configStorage([LLM_CONFIG]) },
                { provide: EmbeddingConfigStorageService, useValue: configStorage(EMBEDDING_CONFIGS) },
                { provide: RealtimeConfigStorageService, useValue: configStorage([]) },
                { provide: TranscriptionConfigStorageService, useValue: configStorage([]) },
                {
                    provide: PermissionsService,
                    useValue: {
                        active: signal(null),
                        can: (_resource: unknown, action: ActionCode) => canUpdate || action !== ActionCode.Update,
                        canAny: () => true,
                    },
                },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                { provide: Dialog, useValue: { open: dialogOpen } },
            ],
        });
        backend = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(DefaultLlmsSectionComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        backend.expectOne({ method: 'GET', url: DEFAULT_MODELS_URL }).flush(defaults);
        fixture.detectChanges();
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => {
        backend.verify();
        vi.unstubAllGlobals();
    });

    const overlay = (): HTMLElement => TestBed.inject(OverlayContainer).getContainerElement();

    function texts(selector: string, root: Element = element): string[] {
        return Array.from(root.querySelectorAll(selector), (node) => node.textContent!.trim());
    }

    function card(title: string): HTMLElement {
        return Array.from(element.querySelectorAll<HTMLElement>('.default-llms-card')).find(
            (candidate) => candidate.querySelector('.default-llms-card__title')!.textContent!.trim() === title
        )!;
    }

    function trigger(title: string): HTMLElement {
        return card(title).querySelector<HTMLElement>('app-llm-model-selector .selected-model')!;
    }

    function openSelect(title: string): HTMLElement {
        trigger(title).click();
        fixture.detectChanges();
        return overlay();
    }

    function expectSave(field: string, configId: number | null): void {
        const save = backend.expectOne({ method: 'PUT', url: DEFAULT_MODELS_URL });
        expect(save.request.body).toEqual({ [field]: configId });
        save.flush({ ...NO_DEFAULTS, [field]: configId });
        fixture.detectChanges();
    }

    it('shows the four default roles in one ungrouped list, without the voice ones', () => {
        render();

        expect(texts('.default-llms-card__title')).toEqual([
            'Agent LLM',
            'Flow Assistant LLM',
            'Classification Decision Table LLM',
            'Embedding Model',
        ]);
        for (const groupTitle of ['For Agents', 'For Flows', 'For Knowledge']) {
            expect(element.textContent).not.toContain(groupTitle);
        }
    });

    it.each([
        { title: 'Flow Assistant LLM', model: 'gpt-4.1', field: 'flow_assistant_llm_config' },
        { title: 'Classification Decision Table LLM', model: 'gpt-4.1', field: 'cdt_llm_config' },
        { title: 'Embedding Model', model: 'text-embedding-3-small', field: 'embedding_config' },
    ])('offers the $title configs and saves the pick as $field', ({ title, model, field }) => {
        render();
        const panel = openSelect(title);
        const option = Array.from(panel.querySelectorAll<HTMLElement>('[data-test="llm-model-selector-option"]')).find(
            (candidate) => candidate.querySelector('.model-name')!.textContent!.trim() === model
        )!;

        option.querySelector('button')!.click();

        expectSave(field, 7);
        expect(card(title).classList).toContain('default-llms-card--active');
    });

    it('lists the embedding configs by model name first, the config name second, grouped by provider', () => {
        render();
        const panel = openSelect('Embedding Model');

        expect(texts('.provider-group-label', panel)).toEqual(['OpenAI', 'Ollama']);
        const rows = Array.from(panel.querySelectorAll('[data-test="llm-model-selector-option"]'), (row) => [
            row.querySelector('.model-name')!.textContent!.trim(),
            row.querySelector('.custom-name')!.textContent!.trim(),
        ]);
        expect(rows).toEqual([
            ['text-embedding-3-small', '(Docs search)'],
            ['nomic-embed-text', '(Local search)'],
        ]);
    });

    it('names each select by its card title', () => {
        render();

        const labelId = trigger('Embedding Model').getAttribute('aria-labelledby')!.split(' ')[0];
        expect(document.getElementById(labelId)!.textContent!.trim()).toBe('Embedding Model');
    });

    it('shows the chosen default read-only, with nothing to open or clear, without the Update permission', async () => {
        render({ ...NO_DEFAULTS, embedding_config: 7 }, false);
        // ngModel hands the value to the select a tick after the binding changes.
        await fixture.whenStable();
        fixture.detectChanges();

        const embeddingCard = card('Embedding Model');
        expect(embeddingCard.querySelector('app-llm-model-selector button')).toBeNull();
        expect(embeddingCard.querySelector('.selected-model.readonly .model-name')!.textContent!.trim()).toBe(
            'text-embedding-3-small'
        );
        expect(embeddingCard.querySelector('[aria-label="Clear Embedding Model"]')).toBeNull();
    });

    it.each([
        {
            way: "the select's own Clear",
            clear: (): void => {
                openSelect('Embedding Model').querySelector<HTMLElement>('.dropdown-footer button')!.click();
            },
        },
        {
            way: "the card's X",
            clear: (): void => {
                card('Embedding Model').querySelector<HTMLElement>('[aria-label="Clear Embedding Model"]')!.click();
            },
        },
    ])('clears the default with $way', ({ clear }) => {
        render({ ...NO_DEFAULTS, embedding_config: 7 });

        clear();

        expectSave('embedding_config', null);
        expect(card('Embedding Model').classList).not.toContain('default-llms-card--active');
    });

    it("moves the focus to the card's Add model button when its X clears the default", () => {
        render({ ...NO_DEFAULTS, embedding_config: 7 });
        const embeddingCard = card('Embedding Model');

        embeddingCard.querySelector<HTMLElement>('[aria-label="Clear Embedding Model"]')!.click();

        expect(document.activeElement).toBe(embeddingCard.querySelector('[aria-label="Add model"]'));
        expectSave('embedding_config', null);
    });

    it("creates an embedding model from the embedding select's own + button", () => {
        render();
        const create = openSelect('Embedding Model').querySelector<HTMLElement>(
            '[aria-label="Create embedding model"]'
        )!;

        create.click();

        expect(dialogOpen).toHaveBeenCalledWith(
            ModelConfigDialogComponent,
            expect.objectContaining({ data: { kind: 'embedding' } })
        );
    });
});
