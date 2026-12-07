import { OverlayContainer } from '@angular/cdk/overlay';
import { signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FullLLMConfig, FullLLMConfigService, FullRealtimeConfigService } from '@shared/services';
import { Observable, of, throwError } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { LlmModelSelectorComponent } from './llm-model-selector.component';

function config(id: number, modelName: string): FullLLMConfig {
    return { id, custom_name: '', modelDetails: { name: modelName }, providerDetails: null } as FullLLMConfig;
}

const CONFIGS = [config(1, 'gpt-primary'), config(2, 'claude-backup'), config(3, 'gemini-extra')];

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
            { provide: FullRealtimeConfigService, useValue: {} },
            { provide: PermissionsService, useValue: { active: signal(null), can: () => true, canAny: () => true } },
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
    it('offers every config when nothing is excluded', () => {
        const { fixture, overlay } = render();

        openDropdown(fixture);

        expect(optionNames(overlay)).toEqual(['gpt-primary', 'claude-backup', 'gemini-extra']);
    });

    it('leaves the excluded config out of the options', () => {
        const { fixture, overlay } = render();
        fixture.componentRef.setInput('excludedConfigId', 1);

        openDropdown(fixture);

        expect(optionNames(overlay)).toEqual(['claude-backup', 'gemini-extra']);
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
            case: 'its model, then its config name in brackets',
            defaultConfig: { modelDetails: { name: 'gpt-primary' }, custom_name: 'Primary chat' },
            shown: ['Use Default', 'gpt-primary (Primary chat)'],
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
