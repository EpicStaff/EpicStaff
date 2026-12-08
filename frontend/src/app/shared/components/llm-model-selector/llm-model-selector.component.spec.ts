import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { CreateEmbeddingConfigRequest, EmbeddingConfig } from '@shared/models';
import {
    EmbeddingConfigStorageService,
    FullLLMConfig,
    FullLLMConfigService,
    FullRealtimeConfigService,
} from '@shared/services';
import { of } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { ModelConfigDialogComponent, ModelConfigDialogData } from '../llm-dialogs';
import { LlmModelSelectorComponent } from './llm-model-selector.component';

function config(id: number, modelName: string): FullLLMConfig {
    return { id, custom_name: '', modelDetails: { name: modelName }, providerDetails: null } as FullLLMConfig;
}

const CONFIGS = [config(1, 'gpt-primary'), config(2, 'claude-backup'), config(3, 'gemini-extra')];

function render(configs: FullLLMConfig[] = CONFIGS): {
    fixture: ComponentFixture<LlmModelSelectorComponent>;
    overlay: HTMLElement;
} {
    TestBed.configureTestingModule({
        providers: [
            {
                provide: FullLLMConfigService,
                useValue: { fullLLMConfigs: signal(configs), getFullLLMConfigs: () => of(configs) },
            },
            { provide: FullRealtimeConfigService, useValue: {} },
            { provide: PermissionsService, useValue: { active: signal(null), can: () => true, canAny: () => true } },
        ],
    });
    const fixture = TestBed.createComponent(LlmModelSelectorComponent);
    fixture.detectChanges();
    return { fixture, overlay: TestBed.inject(OverlayContainer).getContainerElement() };
}

function openDropdown(fixture: ComponentFixture<LlmModelSelectorComponent>): void {
    fixture.nativeElement.querySelector('.selected-model').click();
    fixture.detectChanges();
}

function optionNames(overlay: HTMLElement): string[] {
    return Array.from(overlay.querySelectorAll('.models-list .model-name')).map((el) => el.textContent?.trim() ?? '');
}

// jsdom has no ResizeObserver; the options' overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('LlmModelSelectorComponent excludedConfigId', () => {
    it.each([
        { excludedConfigId: null, offered: ['gpt-primary', 'claude-backup', 'gemini-extra'] },
        { excludedConfigId: 1, offered: ['claude-backup', 'gemini-extra'] },
    ])('with excludedConfigId $excludedConfigId, offers $offered', ({ excludedConfigId, offered }) => {
        const { fixture, overlay } = render();
        fixture.componentRef.setInput('excludedConfigId', excludedConfigId);

        openDropdown(fixture);

        expect(optionNames(overlay)).toEqual(offered);
    });

    it('still shows the excluded config when it is the current selection', () => {
        const { fixture } = render();
        fixture.componentInstance.writeValue(1);
        fixture.componentRef.setInput('excludedConfigId', 1);
        fixture.detectChanges();

        expect(fixture.nativeElement.querySelector('.selected-model .model-name').textContent).toContain('gpt-primary');
    });
});

describe('LlmModelSelectorComponent Clear', () => {
    it('emits modelSelected, so a consumer that autosaves on selection also saves a cleared value', () => {
        const { fixture, overlay } = render();
        const onChange = vi.fn();
        const emitted: unknown[] = [];
        fixture.componentInstance.registerOnChange(onChange);
        fixture.componentInstance.modelSelected.subscribe((id) => emitted.push(id));
        fixture.componentInstance.writeValue(2);
        fixture.detectChanges();

        openDropdown(fixture);
        overlay.querySelector<HTMLElement>('.dropdown-footer button')!.click();

        expect(onChange).toHaveBeenCalledWith(null);
        expect(emitted).toEqual([undefined]);
    });
});

describe('LlmModelSelectorComponent review state of the selected config', () => {
    const needsReview = {
        ...config(4, 'gpt-legacy'),
        needs_review: true,
        review_reasons: ['Model was removed from the catalog'],
    } as FullLLMConfig;
    const reviewed = { ...config(5, 'gpt-current'), needs_review: false, review_reasons: [] } as FullLLMConfig;

    function selectAndGetTrigger(selected: FullLLMConfig): {
        trigger: HTMLButtonElement;
        tooltip: MatTooltip;
        placeholder: string;
    } {
        const { fixture } = render([needsReview, reviewed]);
        fixture.componentInstance.writeValue(selected.id);
        fixture.detectChanges();
        const triggerDebug = fixture.debugElement.query(By.css('button.selected-model'));
        return {
            trigger: triggerDebug.nativeElement,
            tooltip: triggerDebug.injector.get(MatTooltip),
            placeholder: fixture.componentInstance.placeholder,
        };
    }

    it('flags the trigger and puts the reasons in its tooltip instead of the placeholder', () => {
        const { trigger, tooltip } = selectAndGetTrigger(needsReview);

        expect(trigger.querySelector('.review-icon')).not.toBeNull();
        expect(trigger.textContent).toContain('Model was removed from the catalog');
        expect(tooltip.message).toContain('Model was removed from the catalog');
    });

    it('keeps the placeholder tooltip and no flag for a config that needs no review', () => {
        const { trigger, tooltip, placeholder } = selectAndGetTrigger(reviewed);

        expect(trigger.querySelector('.review-icon')).toBeNull();
        expect(tooltip.message).toBe(placeholder);
    });
});

describe('LlmModelSelectorComponent of kind embedding', () => {
    const EMBEDDING_CONFIGS_URL = '/api/embedding-configs/?limit=1000';

    function embeddingConfig(id: number, modelName: string): EmbeddingConfig {
        return { id, custom_name: '', model_name: modelName, provider: 'openai' } as EmbeddingConfig;
    }

    let http: HttpTestingController;
    let dialogOpen: Mock;

    /** The selector of embedding configs, its configs load answered with `configs`; the LLM pool holds others. */
    function renderEmbedding(configs: EmbeddingConfig[]): {
        fixture: ComponentFixture<LlmModelSelectorComponent>;
        overlay: HTMLElement;
    } {
        dialogOpen = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                {
                    provide: FullLLMConfigService,
                    useValue: { fullLLMConfigs: signal(CONFIGS), getFullLLMConfigs: () => of(CONFIGS) },
                },
                { provide: FullRealtimeConfigService, useValue: {} },
                {
                    provide: PermissionsService,
                    useValue: { active: signal(null), can: () => true, canAny: () => true },
                },
                { provide: Dialog, useValue: { open: dialogOpen } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        const fixture = TestBed.createComponent(LlmModelSelectorComponent);
        fixture.componentRef.setInput('kind', 'embedding');
        fixture.detectChanges();
        http.expectOne({ method: 'GET', url: EMBEDDING_CONFIGS_URL }).flush({
            count: configs.length,
            next: null,
            previous: null,
            results: configs,
        });
        fixture.detectChanges();
        return { fixture, overlay: TestBed.inject(OverlayContainer).getContainerElement() };
    }

    afterEach(() => http.verify());

    it('loads and offers the embedding configs by their model name, and picks one by its id', () => {
        const { fixture, overlay } = renderEmbedding([
            embeddingConfig(11, 'text-embedding-3-small'),
            embeddingConfig(12, 'text-embedding-3-large'),
        ]);
        const onChange = vi.fn();
        fixture.componentInstance.registerOnChange(onChange);

        openDropdown(fixture);
        expect(optionNames(overlay)).toEqual(['text-embedding-3-small', 'text-embedding-3-large']);

        Array.from(overlay.querySelectorAll<HTMLButtonElement>('app-llm-model-item button'))[1].click();

        expect(onChange).toHaveBeenCalledWith(12);
    });

    it('offers an embedding config created after it loaded', () => {
        const { fixture, overlay } = renderEmbedding([embeddingConfig(11, 'text-embedding-3-small')]);

        TestBed.inject(EmbeddingConfigStorageService)
            .createConfig({ custom_name: '', api_key_secret_id: null, model: 5 } as CreateEmbeddingConfigRequest)
            .subscribe();
        http.expectOne({ method: 'POST', url: '/api/embedding-configs/' }).flush(
            embeddingConfig(13, 'embed-multilingual')
        );
        openDropdown(fixture);

        expect(optionNames(overlay)).toEqual(['embed-multilingual', 'text-embedding-3-small']);
    });

    it('creates an embedding config, not an LLM one, from its "+" button', () => {
        const { fixture, overlay } = renderEmbedding([]);

        openDropdown(fixture);
        overlay.querySelector<HTMLButtonElement>('.create-btn')!.click();

        expect(dialogOpen).toHaveBeenCalledTimes(1);
        const [dialogComponent, dialogConfig] = dialogOpen.mock.calls[0];
        expect(dialogComponent).toBe(ModelConfigDialogComponent);
        expect((dialogConfig as { data: ModelConfigDialogData }).data.kind).toBe('embedding');
    });
});
