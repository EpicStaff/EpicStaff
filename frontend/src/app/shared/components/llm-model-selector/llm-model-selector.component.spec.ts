import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { CreateEmbeddingConfigRequest, EmbeddingConfig } from '@shared/models';
import {
    EmbeddingConfigStorageService,
    FullDecisionConfig,
    FullDecisionConfigService,
    FullLLMConfig,
    FullLLMConfigService,
} from '@shared/services';
import { Observable, of, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { ModelConfigDialogComponent, ModelConfigDialogData } from '../llm-dialogs';
import { LlmModelSelectorComponent } from './llm-model-selector.component';

function config(id: number, modelName: string): FullLLMConfig {
    return { id, custom_name: '', modelDetails: { name: modelName }, providerDetails: null } as FullLLMConfig;
}

const CONFIGS = [config(1, 'gpt-primary'), config(2, 'claude-backup'), config(3, 'gemini-extra')];

/** The selector reads the names of binned configs from the server. */
const RECYCLE_BIN_HTTP = [
    provideHttpClient(),
    provideHttpClientTesting(),
    { provide: ConfigService, useValue: { apiUrl: '/api/' } },
];

/** Renders the selector over a config list that `load` answers (by default: the three configs, loaded). */
function render(
    load: { configs: FullLLMConfig[]; load$: Observable<FullLLMConfig[]> } = { configs: CONFIGS, load$: of(CONFIGS) }
): {
    fixture: ComponentFixture<LlmModelSelectorComponent>;
    configs: WritableSignal<FullLLMConfig[]>;
    overlay: HTMLElement;
} {
    const configs = signal(load.configs);
    TestBed.configureTestingModule({
        providers: [
            {
                provide: FullLLMConfigService,
                useValue: { fullLLMConfigs: configs, getFullLLMConfigs: () => load.load$ },
            },
            { provide: PermissionsService, useValue: { active: signal(null), can: () => true, canAny: () => true } },
            ...RECYCLE_BIN_HTTP,
        ],
    });
    const fixture = TestBed.createComponent(LlmModelSelectorComponent);
    fixture.detectChanges();
    return { fixture, configs, overlay: TestBed.inject(OverlayContainer).getContainerElement() };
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

describe('LlmModelSelectorComponent "Use Default"', () => {
    /** How the option or the trigger shows the default: "Use Default", then the default's names in grey, when known. */
    function shownNames(element: Element): string[] {
        const label = element.cloneNode(true) as Element;
        label.querySelectorAll('.custom-name').forEach((configName) => configName.remove());
        const configNames = Array.from(element.querySelectorAll('.custom-name'), (name) => name.textContent!.trim());
        return [label.textContent!.trim(), ...configNames];
    }

    it.each([
        {
            case: 'its model, then its config name',
            defaultConfig: { modelDetails: { name: 'gpt-primary' }, custom_name: 'Primary chat' },
            shown: ['Use Default', 'gpt-primary · Primary chat'],
        },
        {
            case: 'its model alone for a config without a name',
            defaultConfig: { modelDetails: { name: 'gpt-primary' }, custom_name: '' },
            shown: ['Use Default', 'gpt-primary'],
        },
        {
            case: 'its config name alone while the model is unknown',
            defaultConfig: { modelDetails: null, custom_name: 'Primary chat' },
            shown: ['Use Default', 'Primary chat'],
        },
    ])('names the default by $case', ({ defaultConfig, shown }) => {
        const { fixture, configs, overlay } = render();
        configs.set([{ ...CONFIGS[0], ...defaultConfig } as FullLLMConfig, ...CONFIGS.slice(1)]);
        fixture.componentRef.setInput('defaultConfigOption', { configId: 1, unavailableHint: '' });
        fixture.componentInstance.writeValue('use-default');
        fixture.detectChanges();

        const trigger = fixture.nativeElement.querySelector('[data-test="llm-model-selector-default-value"]');
        expect(shownNames(trigger)).toEqual(shown);
        openDropdown(fixture);
        const defaultOption = overlay.querySelector('[data-test="llm-model-selector-default-option"]')!;
        expect(shownNames(defaultOption)).toEqual(shown);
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
        expect(emitted).toEqual([null]);
    });
});

describe('LlmModelSelectorComponent empty list', () => {
    it.each([
        {
            case: 'loading the configs failed',
            load$: throwError(() => new Error('Server Error')),
            message: "Couldn't load models. Try again later.",
        },
        { case: 'the configs loaded and there are none', load$: of([]), message: 'No matching models found' },
    ])('says why the list is empty when $case', ({ load$, message }) => {
        const { fixture, overlay } = render({ configs: [], load$ });

        openDropdown(fixture);

        const status = overlay.querySelector('[data-test="llm-model-selector-empty"]');
        expect(status?.getAttribute('role')).toBe('status');
        expect(status?.textContent?.trim()).toBe(message);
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
        const { fixture } = render({ configs: [needsReview, reviewed], load$: of([needsReview, reviewed]) });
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

    afterEach(() => {
        // The names of binned configs, which these tests are not about.
        http.match((request) => request.url === '/api/embedding-configs/recycle-bin/');
        http.verify();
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

describe('LlmModelSelectorComponent of kind decision', () => {
    function decisionConfig(
        id: number,
        provider: string,
        modelName: string,
        configName: string,
        reviewReasons: string[] = []
    ): FullDecisionConfig {
        return {
            id,
            custom_name: configName,
            provider,
            modelDetails: { name: modelName },
            providerDetails: { name: provider },
            needs_review: reviewReasons.length > 0,
            review_reasons: reviewReasons,
        } as FullDecisionConfig;
    }

    const DECISION_CONFIGS = [
        decisionConfig(21, 'typesafe', 'typesafe/jev-1.14.0', 'jev'),
        decisionConfig(22, 'cloudflare', 'cloudflare/clef', 'clef', ['Model was removed from the catalog']),
        decisionConfig(23, 'typesafe', 'typesafe/jev-2.0.0', 'jev next'),
    ];

    let dialogOpen: Mock;

    /** The selector of decision model configs; the LLM pool holds other configs, which it must not offer. */
    function renderDecision(): { fixture: ComponentFixture<LlmModelSelectorComponent>; overlay: HTMLElement } {
        dialogOpen = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: FullLLMConfigService,
                    useValue: { fullLLMConfigs: signal(CONFIGS), getFullLLMConfigs: () => of(CONFIGS) },
                },
                {
                    provide: FullDecisionConfigService,
                    useValue: {
                        fullDecisionConfigs: signal(DECISION_CONFIGS),
                        getFullDecisionConfigs: () => of(DECISION_CONFIGS),
                    },
                },
                {
                    provide: PermissionsService,
                    useValue: { active: signal(null), can: () => true, canAny: () => true },
                },
                { provide: Dialog, useValue: { open: dialogOpen } },
                ...RECYCLE_BIN_HTTP,
            ],
        });
        const fixture = TestBed.createComponent(LlmModelSelectorComponent);
        fixture.componentRef.setInput('kind', 'decision');
        fixture.detectChanges();
        return { fixture, overlay: TestBed.inject(OverlayContainer).getContainerElement() };
    }

    it('lists the decision model configs under their provider, each by its model and its name, flagging one to review', () => {
        const { fixture, overlay } = renderDecision();

        openDropdown(fixture);

        const shown = Array.from(overlay.querySelector('.models-list')!.children, (row) =>
            row.matches('.provider-group-label')
                ? `group ${row.textContent!.trim()}`
                : [row.querySelector('.model-name'), row.querySelector('.custom-name')]
                      .map((name) => name!.textContent!.trim())
                      .join(' | ')
        );
        expect(shown).toEqual([
            'group TypeSafe',
            'typesafe/jev-1.14.0 | jev',
            'typesafe/jev-2.0.0 | jev next',
            'group Cloudflare Workers AI',
            'cloudflare/clef | clef',
        ]);
        const options = Array.from(overlay.querySelectorAll<HTMLButtonElement>('.models-list button'));
        const flagged = options.filter((option) => option.textContent!.includes('Model was removed from the catalog'));
        expect(flagged.map((option) => option.querySelector('.custom-name')!.textContent!.trim())).toEqual(['clef']);
    });

    it('creates a decision model config from its "Create decision model" button', () => {
        const { fixture, overlay } = renderDecision();

        openDropdown(fixture);
        overlay.querySelector<HTMLButtonElement>('button[aria-label="Create decision model"]')!.click();

        expect(dialogOpen).toHaveBeenCalledTimes(1);
        const [dialogComponent, dialogConfig] = dialogOpen.mock.calls[0];
        expect(dialogComponent).toBe(ModelConfigDialogComponent);
        expect((dialogConfig as { data: ModelConfigDialogData }).data).toEqual({ kind: 'decision' });
    });
});

describe('LlmModelSelectorComponent with a config in the recycle bin', () => {
    const NOTE = "This model configuration is in the recycle bin, so it can't be used.";
    const HOW_TO_FIX = 'Restore it from the Recycle Bin, or pick another one.';
    const BINNED = { id: 9, name: 'Old chat' };

    /** The selector with `value`, once the server has said that `binned` is in the recycle bin. */
    function renderWithBin(
        value: number | 'use-default',
        inputs: Record<string, unknown> = {},
        binned = BINNED
    ): { fixture: ComponentFixture<LlmModelSelectorComponent>; overlay: HTMLElement } {
        const { fixture, overlay } = render();
        Object.entries(inputs).forEach(([name, input]) => fixture.componentRef.setInput(name, input));
        fixture.componentInstance.writeValue(value);
        fixture.detectChanges();
        TestBed.inject(HttpTestingController)
            .match((request) => request.url === '/api/llm-configs/recycle-bin/')
            .forEach((request) => request.flush({ count: 1, next: null, previous: null, results: [binned] }));
        fixture.detectChanges();
        return { fixture, overlay };
    }

    function shownText(element: Element): string {
        return element.textContent!.replace(/\s+/g, ' ').trim();
    }

    it('shows the selected one by its name with a note on what to do', () => {
        const { fixture } = renderWithBin(BINNED.id);

        expect(shownText(fixture.nativeElement.querySelector('.selected-model'))).toContain(
            'Old chat (in the recycle bin)'
        );
        expect(shownText(fixture.nativeElement)).toContain(`${NOTE} ${HOW_TO_FIX}`);
    });

    it('tells a read-only viewer only that it cannot be used', () => {
        const { fixture } = renderWithBin(BINNED.id, { readonly: true });

        expect(shownText(fixture.nativeElement)).toContain('Old chat (in the recycle bin)');
        expect(shownText(fixture.nativeElement)).toContain(NOTE);
        expect(shownText(fixture.nativeElement)).not.toContain(HOW_TO_FIX);
    });

    it('never offers it in the list, and Clear removes it', () => {
        const { fixture, overlay } = renderWithBin(BINNED.id);
        const onChange = vi.fn();
        fixture.componentInstance.registerOnChange(onChange);

        openDropdown(fixture);
        const offered = optionNames(overlay);
        overlay.querySelector<HTMLElement>('.dropdown-footer button')!.click();
        fixture.detectChanges();

        expect(offered).toEqual(['gpt-primary', 'claude-backup', 'gemini-extra']);
        expect(onChange).toHaveBeenCalledExactlyOnceWith(null);
        expect(shownText(fixture.nativeElement)).not.toContain('(in the recycle bin)');
    });

    it('says that the default the field follows is in the recycle bin', () => {
        const { fixture } = renderWithBin('use-default', {
            defaultConfigOption: { configId: BINNED.id, unavailableHint: '' },
        });

        const trigger = shownText(fixture.nativeElement.querySelector('.selected-model'));
        expect(trigger).toContain('Use Default');
        expect(trigger).toContain('Old chat (in the recycle bin)');
        expect(shownText(fixture.nativeElement)).toContain(
            "The organization's default model is in the recycle bin, so it can't be used."
        );
    });

    it('takes a listed config for a live one, though the names of binned ones still hold it', () => {
        const { fixture, overlay } = renderWithBin(
            1,
            { defaultConfigOption: { configId: 1, unavailableHint: '' } },
            { id: 1, name: 'Restored since' }
        );

        expect(shownText(fixture.nativeElement.querySelector('.selected-model'))).toBe('gpt-primary');
        expect(shownText(fixture.nativeElement)).not.toContain('recycle bin');
        openDropdown(fixture);
        const useDefault = overlay.querySelector<HTMLButtonElement>('[data-test="llm-model-selector-default-option"]')!;
        expect(useDefault.disabled).toBe(false);
    });

    it('shows no note for a config that is not in the recycle bin', () => {
        const { fixture } = renderWithBin(1);

        expect(shownText(fixture.nativeElement.querySelector('.selected-model'))).toBe('gpt-primary');
        expect(shownText(fixture.nativeElement)).not.toContain('recycle bin');
    });
});

describe('LlmModelSelectorComponent focus when the list closes', () => {
    function trigger(fixture: ComponentFixture<LlmModelSelectorComponent>): HTMLButtonElement {
        return fixture.nativeElement.querySelector('.selected-model');
    }

    /** A real click focuses the trigger before it opens the list. */
    function openFromTrigger(fixture: ComponentFixture<LlmModelSelectorComponent>): void {
        trigger(fixture).focus();
        openDropdown(fixture);
    }

    it.each([
        { after: 'a pick', close: (option: HTMLButtonElement): void => option.click() },
        {
            after: 'Escape',
            // As a browser sends it: the CDK overlay reads `keyCode`, the list reads `key`.
            close: (): void => {
                document.body.dispatchEvent(
                    new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true, cancelable: true })
                );
            },
        },
    ])('closes the list and gives the focus back to the trigger after $after', ({ close }) => {
        const { fixture, overlay } = render();
        openFromTrigger(fixture);
        const option = overlay.querySelector<HTMLButtonElement>('[data-test="llm-model-selector-option"] button')!;
        option.focus();

        close(option);
        fixture.detectChanges();

        expect(optionNames(overlay)).toEqual([]);
        expect(document.activeElement).toBe(trigger(fixture));
    });

    it('closes the list on a click outside it and gives the focus back to the trigger', () => {
        const { fixture, overlay } = render();
        openFromTrigger(fixture);
        overlay.querySelector<HTMLButtonElement>('[data-test="llm-model-selector-option"] button')!.focus();
        expect(optionNames(overlay)).toHaveLength(3);

        // A click outside lands on the transparent backdrop; pressing it takes the focus off the list first.
        (document.activeElement as HTMLElement).blur();
        overlay.querySelector<HTMLElement>('.cdk-overlay-backdrop')!.click();
        fixture.detectChanges();

        expect(optionNames(overlay)).toEqual([]);
        expect(document.activeElement).toBe(trigger(fixture));
    });
});
