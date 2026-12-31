import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, CUSTOM_ELEMENTS_SCHEMA, forwardRef, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ControlValueAccessor, NG_VALUE_ACCESSOR, ReactiveFormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { AppSvgIconComponent, HelpTooltipComponent, LlmModelSelectorComponent } from '@shared/components';
import { EnterBlurDirective, HasPermissionDirective } from '@shared/directives';
import { ActionCode, GetDefaultModelsResponse, ResourceCode } from '@shared/models';
import {
    BinnedModelConfigsService,
    DefaultModelsStorageService,
    FullLLMConfig,
    FullLLMConfigService,
} from '@shared/services';
import { of } from 'rxjs';

import { GuidedTourService } from '../../../../../../core/guided-tour';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../services/config';
import { ToastService } from '../../../../../../services/notifications';
import { AgentDefinition } from '../../../../models/agent-definition.model';
import { RealtimeAgentDefinition } from '../../../../models/realtime-agent-definition.model';
import { RealtimeAgentDefinitionsApiService } from '../../../../services/realtime-agent-definitions-api.service';
import {
    AgentAdditionalSettingsData,
    AgentAdditionalSettingsResult,
} from './agent-additional-settings-dialog/agent-additional-settings-dialog.component';
import { AgentDetailComponent, AgentSavePayload } from './agent-detail.component';

function llmConfig(id: number, modelName: string): FullLLMConfig {
    return { id, custom_name: '', modelDetails: { name: modelName }, providerDetails: null } as FullLLMConfig;
}

const CONFIGS = [llmConfig(1, 'gpt-primary'), llmConfig(2, 'claude-backup'), llmConfig(3, 'gemini-extra')];

const AGENT: AgentDefinition = {
    id: 3,
    org: 1,
    name: 'CV Processor',
    labels: [],
    description: '',
    instructions: '',
    instruction_list: [],
    llm_config: 1,
    use_default_llm_config: false,
    fallback_llm_config: 2,
    agent_definition_realtime_config_id: null,
    has_realtime_definition: false,
    default_surfaces: [],
    metadata: {},
    max_iter: 20,
    max_rpm: 10,
    max_execution_time: 60,
    max_retry_limit: 2,
    default_temperature: 0.7,
    max_tool_calls: 15,
    tool_timeout: 300,
    max_consecutive_failures: 3,
    schema_max_retries: 2,
    created_at: null,
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

const DEFAULT_MODELS_URL = '/api/default-models/';

/** The organization's default models, as `GET default-models/` returns them. */
function defaultModels(agentDefault: number | null): GetDefaultModelsResponse {
    return {
        id: 1,
        agent_llm_config: agentDefault,
        flow_assistant_llm_config: null,
        cdt_llm_config: null,
        embedding_config: null,
    };
}

function answerDefaultModels(agentDefault: number | null): void {
    TestBed.inject(HttpTestingController).expectOne(DEFAULT_MODELS_URL).flush(defaultModels(agentDefault));
}

/**
 * Renders the editor. `defaultsLoadedFirst` answers the organization's default models before the editor opens, as when
 * another page loaded them; without it the request stays open until a test answers it with `answerDefaultModels`.
 * `existingAgents` seeds the sibling list the editor checks for duplicate names.
 */
function render(
    agent: AgentDefinition | null,
    isCreating = false,
    defaultsLoadedFirst?: { agentDefault: number | null },
    existingAgents: AgentDefinition[] = []
): {
    fixture: ComponentFixture<AgentDetailComponent>;
    saved: AgentSavePayload[];
    overlay: HTMLElement;
} {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            {
                provide: FullLLMConfigService,
                useValue: { fullLLMConfigs: signal(CONFIGS), getFullLLMConfigs: () => of(CONFIGS) },
            },
            { provide: PermissionsService, useValue: { active: signal(null), can: () => true, canAny: () => true } },
            { provide: ToastService, useValue: {} },
            { provide: RealtimeAgentDefinitionsApiService, useValue: {} },
            // Voice on, as these specs leave the voice settings alone either way.
            { provide: ConfigService, useValue: { apiUrl: '/api/', isRealtimeEnabled: true } },
            // The editor reads GuidedTourService.activeTour() to suppress instruction side effects during the tour;
            // these specs never run a tour, so a signal(null) covers every read without pulling in the engine.
            { provide: GuidedTourService, useValue: { activeTour: signal(null) } },
        ],
    });
    TestBed.overrideComponent(AgentDetailComponent, {
        set: {
            imports: [
                ReactiveFormsModule,
                EnterBlurDirective,
                AppSvgIconComponent,
                LlmModelSelectorComponent,
                HelpTooltipComponent,
                MatTooltipModule,
                HasPermissionDirective,
            ],
            schemas: [CUSTOM_ELEMENTS_SCHEMA],
        },
    });
    if (defaultsLoadedFirst) {
        TestBed.inject(DefaultModelsStorageService).loadDefaultModels().subscribe();
        answerDefaultModels(defaultsLoadedFirst.agentDefault);
    }
    const fixture = TestBed.createComponent(AgentDetailComponent);
    fixture.componentRef.setInput('agent', agent);
    fixture.componentRef.setInput('isCreating', isCreating);
    fixture.componentRef.setInput('existingAgents', existingAgents);
    fixture.detectChanges();
    const saved: AgentSavePayload[] = [];
    fixture.componentInstance.save.subscribe((payload) => saved.push(payload));
    return { fixture, saved, overlay: TestBed.inject(OverlayContainer).getContainerElement() };
}

const PRIMARY = 0;
const FALLBACK = 1;

function selectorTrigger(fixture: ComponentFixture<AgentDetailComponent>, index: number): HTMLElement {
    return fixture.nativeElement.querySelectorAll('app-llm-model-selector .selected-model')[index];
}

function pickOption(
    fixture: ComponentFixture<AgentDetailComponent>,
    overlay: HTMLElement,
    index: number,
    modelName: string
): void {
    selectorTrigger(fixture, index).click();
    fixture.detectChanges();
    const option = Array.from(overlay.querySelectorAll<HTMLElement>('.model-item')).find((item) =>
        item.textContent?.includes(modelName)
    );
    option!.click();
    fixture.detectChanges();
}

function clearSelection(fixture: ComponentFixture<AgentDetailComponent>, overlay: HTMLElement, index: number): void {
    selectorTrigger(fixture, index).click();
    fixture.detectChanges();
    overlay.querySelector<HTMLElement>('.dropdown-footer button')!.click();
    fixture.detectChanges();
}

function typeName(fixture: ComponentFixture<AgentDetailComponent>, name: string): void {
    const input = fixture.nativeElement.querySelector('input[aria-label="Agent Name"]') as HTMLInputElement;
    input.value = name;
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    fixture.detectChanges();
}

// jsdom has no ResizeObserver; the selector's overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AgentDetailComponent fallback LLM', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('saves a newly picked fallback together with the primary', () => {
        const { fixture, saved, overlay } = render({ ...AGENT, fallback_llm_config: null });

        pickOption(fixture, overlay, FALLBACK, 'gemini-extra');

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: 1, fallback_llm_config: 3 });
    });

    it('does not offer the primary as a fallback', () => {
        const { fixture, overlay } = render({ ...AGENT, fallback_llm_config: null });

        selectorTrigger(fixture, FALLBACK).click();
        fixture.detectChanges();

        const names = Array.from(overlay.querySelectorAll('.models-list .model-name')).map((el) =>
            el.textContent?.trim()
        );
        expect(names).toEqual(['claude-backup', 'gemini-extra']);
    });

    it('saves a cleared fallback', () => {
        const { fixture, saved, overlay } = render(AGENT);

        clearSelection(fixture, overlay, FALLBACK);

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: 1, fallback_llm_config: null });
    });

    it('clears the fallback in the same save when the primary is changed to it', () => {
        const { fixture, saved, overlay } = render(AGENT);

        pickOption(fixture, overlay, PRIMARY, 'claude-backup');

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: 2, fallback_llm_config: null });
        expect(selectorTrigger(fixture, FALLBACK).textContent).not.toContain('claude-backup');
    });

    it('clears the fallback in the same save when the primary is cleared', () => {
        const { fixture, saved, overlay } = render(AGENT);

        clearSelection(fixture, overlay, PRIMARY);

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: null, fallback_llm_config: null });
    });

    it('keeps the fallback when the primary is changed to a different config', () => {
        const { fixture, saved, overlay } = render(AGENT);

        pickOption(fixture, overlay, PRIMARY, 'gemini-extra');

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: 3, fallback_llm_config: 2 });
    });

    it('locks the fallback selector while there is no primary', () => {
        const { fixture } = render({ ...AGENT, llm_config: null, fallback_llm_config: null });

        selectorTrigger(fixture, FALLBACK).click();
        fixture.detectChanges();

        expect(selectorTrigger(fixture, FALLBACK).classList).toContain('readonly');
        expect(TestBed.inject(OverlayContainer).getContainerElement().querySelector('.dropdown-menu')).toBeNull();
    });
});

describe('AgentDetailComponent unsaved edits', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** What the editor last told the page: does it hold edits that aren't saved? */
    function lastDirty(fixture: ComponentFixture<AgentDetailComponent>): () => boolean | undefined {
        const emitted: boolean[] = [];
        fixture.componentInstance.dirtyChange.subscribe((dirty) => emitted.push(dirty));
        return () => emitted.at(-1);
    }

    it('counts a model picked on a nameless draft as unsaved, since the draft is not created', () => {
        const { fixture, saved, overlay } = render(null, true);
        const dirty = lastDirty(fixture);

        pickOption(fixture, overlay, PRIMARY, 'gpt-primary');

        expect(saved).toEqual([]);
        expect(dirty()).toBe(true);
    });

    it('keeps a draft unsaved when creating it fails', () => {
        const { fixture, saved } = render(null, true);
        typeName(fixture, 'CV Processor');
        expect(saved).toHaveLength(1);
        // The page took the save as the end of the edits; the failure has to say otherwise.
        const dirty = lastDirty(fixture);

        fixture.componentRef.setInput('saveErrorTick', 1);
        fixture.detectChanges();

        expect(dirty()).toBe(true);
    });

    it('saves a model picked while the draft was being created, and is unsaved until then', () => {
        const { fixture, saved, overlay } = render(null, true);
        typeName(fixture, 'CV Processor');
        pickOption(fixture, overlay, PRIMARY, 'gpt-primary');
        const events: string[] = [];
        fixture.componentInstance.dirtyChange.subscribe((dirty) => events.push(`dirty:${dirty}`));
        fixture.componentInstance.save.subscribe(() => events.push('save'));

        fixture.componentRef.setInput('isCreating', false);
        fixture.componentRef.setInput('createdFromDraft', true);
        fixture.componentRef.setInput('agent', {
            ...AGENT,
            name: 'CV Processor',
            llm_config: null,
            fallback_llm_config: null,
        });
        fixture.detectChanges();

        // The page hears "unsaved" right before the save that clears it.
        expect(events.slice(-2)).toEqual(['dirty:true', 'save']);
        expect(saved.at(-1)).toMatchObject({ id: AGENT.id, llm_config: 1 });
    });

    it('shows what the server created for fields not edited while the draft was being created', () => {
        const { fixture, saved } = render(null, true);
        // Adding an instruction to a nameless draft creates it; the store names it.
        fixture.debugElement
            .query(By.css('app-agent-instructions-list'))
            .triggerEventHandler('instructionListChange', [{ name: 'Instruction 1', content: '' }]);
        expect(saved).toHaveLength(1);

        fixture.componentRef.setInput('isCreating', false);
        fixture.componentRef.setInput('createdFromDraft', true);
        fixture.componentRef.setInput('agent', { ...AGENT, name: 'Untitled Agent' });
        fixture.detectChanges();

        const name = fixture.nativeElement.querySelector('input[aria-label="Agent Name"]') as HTMLInputElement;
        expect(name.value).toBe('Untitled Agent');
        expect(selectorTrigger(fixture, PRIMARY).textContent).toContain('gpt-primary');
        expect(saved).toHaveLength(1);
    });

    it("does not carry a discarded draft's model to the agent opened next", () => {
        const { fixture, saved, overlay } = render(null, true);
        pickOption(fixture, overlay, PRIMARY, 'gpt-primary');

        fixture.componentRef.setInput('isCreating', false);
        fixture.componentRef.setInput('agent', { ...AGENT, llm_config: null, fallback_llm_config: null });
        fixture.detectChanges();

        expect(saved).toEqual([]);
        expect(selectorTrigger(fixture, PRIMARY).textContent).not.toContain('gpt-primary');
    });

    it('counts the saved model picked again as no change', () => {
        const { fixture, saved, overlay } = render(AGENT);
        const dirty = lastDirty(fixture);

        pickOption(fixture, overlay, PRIMARY, 'gpt-primary');

        expect(saved).toEqual([]);
        expect(dirty()).toBe(false);
    });
});

describe('AgentDetailComponent default agent model', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    const AGENT_ON_DEFAULT: AgentDefinition = {
        ...AGENT,
        llm_config: null,
        use_default_llm_config: true,
        fallback_llm_config: null,
    };

    function lastDirty(fixture: ComponentFixture<AgentDetailComponent>): () => boolean | undefined {
        const emitted: boolean[] = [];
        fixture.componentInstance.dirtyChange.subscribe((dirty) => emitted.push(dirty));
        return () => emitted.at(-1);
    }

    function openSelector(fixture: ComponentFixture<AgentDetailComponent>, index: number): void {
        selectorTrigger(fixture, index).click();
        fixture.detectChanges();
    }

    /** The trigger following the default: "Use Default", then the default's names in grey. */
    function shownDefault(trigger: HTMLElement): string[] {
        return Array.from(trigger.querySelectorAll('.model-name, .custom-name'), (name) => name.textContent!.trim());
    }

    function defaultOption(overlay: HTMLElement): HTMLButtonElement | undefined {
        return Array.from(overlay.querySelectorAll<HTMLButtonElement>('button')).find((button) =>
            button.textContent?.includes('Use Default')
        );
    }

    it('preselects the default on a new agent when the defaults were loaded before it opened', () => {
        const { fixture } = render(null, true, { agentDefault: 1 });

        expect(shownDefault(selectorTrigger(fixture, PRIMARY))).toEqual(['Use Default', 'gpt-primary']);
    });

    it('preselects the default on a new agent once the defaults arrive, without counting it as an edit', () => {
        const { fixture } = render(null, true);
        const dirty = lastDirty(fixture);

        answerDefaultModels(1);
        fixture.detectChanges();

        expect(shownDefault(selectorTrigger(fixture, PRIMARY))).toEqual(['Use Default', 'gpt-primary']);
        expect(dirty()).toBe(false);
    });

    it.each([
        {
            when: 'while the defaults are loading',
            answer: (): void => {},
            disabled: false,
            hint: null,
        },
        {
            when: 'after the defaults failed to load',
            answer: (): void => {
                TestBed.inject(HttpTestingController)
                    .expectOne(DEFAULT_MODELS_URL)
                    .flush('boom', { status: 500, statusText: 'Server Error' });
            },
            disabled: false,
            hint: null,
        },
        {
            when: 'once loaded while the organization has no default',
            answer: (): void => answerDefaultModels(null),
            disabled: true,
            hint: 'No default Agent LLM is set. Set one in Settings > AI Models.',
        },
    ])('offers "Use Default" disabled=$disabled, hint=$hint, $when', ({ answer, disabled, hint }) => {
        const { fixture, overlay } = render(null, true);
        answer();
        fixture.detectChanges();

        expect(selectorTrigger(fixture, PRIMARY).textContent?.trim()).toBe('Select AI model');
        openSelector(fixture, PRIMARY);
        const option = defaultOption(overlay)!;
        expect(option.textContent?.trim()).toBe('Use Default');
        expect(option.disabled).toBe(disabled);
        const hintId = option.getAttribute('aria-describedby');
        expect(hintId ? document.getElementById(hintId)?.textContent?.trim() : null).toBe(hint);
        expect(overlay.textContent?.includes('No default')).toBe(hint !== null);
    });

    // The server refuses a new agent that follows a binned default. The binned names may arrive after the preselect.
    it.each([
        { order: 'before', nameBinnedFirst: true },
        { order: 'after', nameBinnedFirst: false },
    ])(
        'starts a draft with no model when the default is in the recycle bin, known $order the defaults',
        ({ nameBinnedFirst }) => {
            const { fixture, saved } = render(null, true);
            const dirty = lastDirty(fixture);
            const answers = [
                (): void => answerDefaultModels(1),
                (): void => TestBed.inject(BinnedModelConfigsService).add('llm', [{ id: 1, name: 'Old chat' }]),
            ];
            for (const answer of nameBinnedFirst ? answers.reverse() : answers) {
                answer();
                fixture.detectChanges();
            }
            expect(dirty()).toBeFalsy();

            typeName(fixture, 'CV Processor');

            expect(saved).toHaveLength(1);
            expect(saved[0]).toMatchObject({ llm_config: null, use_default_llm_config: false });
        }
    );

    it('creates a named draft on the default with no own model', () => {
        const { fixture, saved } = render(null, true);
        answerDefaultModels(1);
        fixture.detectChanges();

        typeName(fixture, 'CV Processor');

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: null, use_default_llm_config: true });
    });

    it('saves an own model picked on an agent that followed the default', () => {
        const { fixture, saved, overlay } = render(AGENT_ON_DEFAULT);
        answerDefaultModels(1);
        fixture.detectChanges();

        pickOption(fixture, overlay, PRIMARY, 'claude-backup');

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: 2, use_default_llm_config: false });
    });

    it('saves the default picked on an agent with its own model', () => {
        const { fixture, saved, overlay } = render({ ...AGENT, fallback_llm_config: null });
        answerDefaultModels(1);
        fixture.detectChanges();

        openSelector(fixture, PRIMARY);
        defaultOption(overlay)!.click();
        fixture.detectChanges();

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: null, use_default_llm_config: true });
    });

    it('lets an agent on the default pick a fallback other than the default', () => {
        const { fixture, saved, overlay } = render(AGENT_ON_DEFAULT);
        answerDefaultModels(1);
        fixture.detectChanges();

        openSelector(fixture, FALLBACK);
        const names = Array.from(overlay.querySelectorAll('.models-list .model-name')).map((el) =>
            el.textContent?.trim()
        );
        expect(names).toEqual(['claude-backup', 'gemini-extra']);
        Array.from(overlay.querySelectorAll<HTMLElement>('.model-item'))
            .find((item) => item.textContent?.includes('gemini-extra'))!
            .click();
        fixture.detectChanges();

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: null, use_default_llm_config: true, fallback_llm_config: 3 });
    });

    it('names each model select by its visible label', () => {
        const { fixture } = render(AGENT);

        const labelOf = (index: number): string | undefined => {
            const labelId = selectorTrigger(fixture, index).getAttribute('aria-labelledby')?.split(' ')[0];
            return labelId ? document.getElementById(labelId)?.textContent?.trim() : undefined;
        };
        expect(labelOf(PRIMARY)).toBe('Model configuration');
        expect(labelOf(FALLBACK)).toBe('Fallback LLM');
    });
});

describe('AgentDetailComponent duplicate name', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    const SIBLING: AgentDefinition = { ...AGENT, id: 11, name: 'Alpha' };

    function duplicateErrorText(fixture: ComponentFixture<AgentDetailComponent>): string | null {
        const host = fixture.nativeElement as HTMLElement;
        const errors = Array.from(host.querySelectorAll<HTMLElement>('.field__error'));
        const match = errors.find((element) => element.textContent?.includes('This name is already used'));
        return match?.textContent?.trim() ?? null;
    }

    it('flags a drafted name that case-insensitively matches an existing agent, blocks save and emits nothing', () => {
        const { fixture, saved } = render(null, true, undefined, [SIBLING]);

        typeName(fixture, 'alpha');

        expect(duplicateErrorText(fixture)).toBe('This name is already used');
        expect(fixture.componentInstance.canSave()).toBe(false);
        expect(saved).toEqual([]);
    });

    it('does not count the edited agent against its own name', () => {
        const self: AgentDefinition = { ...AGENT, id: SIBLING.id, name: 'Alpha' };
        const { fixture } = render(self, false, undefined, [self]);

        typeName(fixture, 'alpha');

        expect(duplicateErrorText(fixture)).toBeNull();
        expect(fixture.componentInstance.canSave()).toBe(true);
    });

    it('clears the error, allows save and emits one on blur for a unique drafted name', () => {
        const { fixture, saved } = render(null, true, undefined, [SIBLING]);

        typeName(fixture, 'Beta');

        expect(duplicateErrorText(fixture)).toBeNull();
        expect(fixture.componentInstance.canSave()).toBe(true);
        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ id: null, name: 'Beta' });
    });

    it('blocks save on the draft creation flow while the typed name is a duplicate', () => {
        const { fixture } = render(null, true, undefined, [SIBLING]);

        typeName(fixture, 'alpha');

        expect(fixture.componentInstance.isCreating()).toBe(true);
        expect(fixture.componentInstance.canSave()).toBe(false);
    });

    it('still autosaves an other-field edit on an existing agent with a duplicate name, carrying the saved name', () => {
        const self: AgentDefinition = { ...AGENT, id: 3, name: 'Alpha', description: '' };
        const beta: AgentDefinition = { ...AGENT, id: 11, name: 'Beta' };
        const { fixture, saved } = render(self, false, undefined, [self, beta]);

        typeName(fixture, 'beta');

        // The duplicate name is still on the form, so the inline error shows and canSave stays true for existing agents.
        expect(duplicateErrorText(fixture)).toBe('This name is already used');
        expect(fixture.componentInstance.canSave()).toBe(true);
        // The name blur alone changes nothing from the snapshot (the saved name is kept), so no emission from it.
        expect(saved).toEqual([]);

        const description = fixture.nativeElement.querySelector(
            'textarea[aria-label="About this Agent"]'
        ) as HTMLTextAreaElement;
        description.value = 'edited description';
        description.dispatchEvent(new Event('input'));
        description.dispatchEvent(new Event('blur'));
        fixture.detectChanges();

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ id: self.id, name: 'Alpha', description: 'edited description' });
    });

    it('emits nothing on an existing agent when only the name is changed to a duplicate', () => {
        const self: AgentDefinition = { ...AGENT, id: 3, name: 'Alpha' };
        const beta: AgentDefinition = { ...AGENT, id: 11, name: 'Beta' };
        const { fixture, saved } = render(self, false, undefined, [self, beta]);

        typeName(fixture, 'beta');

        expect(duplicateErrorText(fixture)).toBe('This name is already used');
        expect(saved).toEqual([]);
    });
});

/** Stands in for the LLM model selector, which loads every LLM configuration of the organization. */
@Component({
    selector: 'app-llm-model-selector',
    template: '',
    providers: [
        { provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => LlmModelSelectorStubComponent), multi: true },
    ],
})
class LlmModelSelectorStubComponent implements ControlValueAccessor {
    readonly excludedConfigId = input<number | null>(null);
    readonly readonly = input(false);

    writeValue(): void {}

    registerOnChange(): void {}

    registerOnTouched(): void {}
}

describe('AgentDetailComponent additional settings', () => {
    const NO_VOICE: RealtimeAgentDefinition = {
        agent_definition: AGENT.id,
        openai_config: null,
        elevenlabs_config: null,
        gemini_config: null,
        voice: '',
        wake_word: null,
        stop_prompt: null,
        language: null,
        voice_recognition_prompt: null,
    };

    /** What the user saved in the dialog: everything as stored. */
    const DIALOG_RESULT: AgentAdditionalSettingsResult = {
        openai_config: null,
        elevenlabs_config: null,
        gemini_config: null,
        voice: '',
        max_iter: AGENT.max_iter,
        max_rpm: AGENT.max_rpm,
        max_execution_time: AGENT.max_execution_time,
        max_retry_limit: AGENT.max_retry_limit,
        max_tool_calls: AGENT.max_tool_calls,
        tool_timeout: AGENT.tool_timeout,
        max_consecutive_failures: AGENT.max_consecutive_failures,
        schema_max_retries: AGENT.schema_max_retries,
    };

    /**
     * Shows the agent, its voice settings answered by `realtimeApi`. Voice is on unless `isRealtimeEnabled` says
     * otherwise; `realtimeApi: 'http'` keeps the real voice API, so its requests reach `HttpTestingController`.
     */
    function renderAgent(
        agent: AgentDefinition,
        realtimeApi: Partial<RealtimeAgentDefinitionsApiService> | 'http' = { getByAgentId: () => of(NO_VOICE) },
        {
            isRealtimeEnabled = true,
            dialogResult = DIALOG_RESULT,
            can = (): boolean => true,
            existingAgents = [],
        }: {
            isRealtimeEnabled?: boolean;
            dialogResult?: AgentAdditionalSettingsResult;
            can?: (resource: ResourceCode, action: ActionCode) => boolean;
            existingAgents?: AgentDefinition[];
        } = {}
    ): {
        fixture: ComponentFixture<AgentDetailComponent>;
        opened: AgentAdditionalSettingsData[];
        saved: AgentSavePayload[];
    } {
        const opened: AgentAdditionalSettingsData[] = [];
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/', isRealtimeEnabled } },
                { provide: PermissionsService, useValue: { can, canAny: () => true } },
                { provide: ToastService, useValue: { error: () => {} } },
                ...(realtimeApi === 'http'
                    ? []
                    : [{ provide: RealtimeAgentDefinitionsApiService, useValue: realtimeApi }]),
                {
                    provide: Dialog,
                    useValue: {
                        open: (_component: unknown, config: { data: AgentAdditionalSettingsData }) => {
                            opened.push(config.data);
                            return { closed: of(dialogResult) };
                        },
                    },
                },
                { provide: GuidedTourService, useValue: { activeTour: signal(null) } },
            ],
        });
        TestBed.overrideComponent(AgentDetailComponent, {
            set: {
                imports: [
                    ReactiveFormsModule,
                    EnterBlurDirective,
                    HasPermissionDirective,
                    LlmModelSelectorStubComponent,
                ],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const fixture = TestBed.createComponent(AgentDetailComponent);
        fixture.componentRef.setInput('agent', agent);
        fixture.componentRef.setInput('existingAgents', existingAgents);
        fixture.detectChanges();
        const saved: AgentSavePayload[] = [];
        fixture.componentInstance.save.subscribe((payload) => saved.push(payload));
        return { fixture, opened, saved };
    }

    function clickAdditionalSettings(fixture: ComponentFixture<AgentDetailComponent>): void {
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('[aria-label="Additional Settings"]')!
            .click();
    }

    it('saves the agent without touching voice settings when the agent has none and no provider is picked', () => {
        const partialUpdate = vi.fn();
        const create = vi.fn();
        const { fixture, saved } = renderAgent(AGENT, {
            getByAgentId: () => of(null),
            partialUpdate,
            create,
        });

        clickAdditionalSettings(fixture);

        expect(partialUpdate).not.toHaveBeenCalled();
        expect(create).not.toHaveBeenCalled();
        expect(saved).toHaveLength(1);
    });

    it('keeps the previously-saved name when the Additional Settings dialog saves on a duplicate typed name', () => {
        const self: AgentDefinition = { ...AGENT, id: 3, name: 'Alpha' };
        const beta: AgentDefinition = { ...AGENT, id: 11, name: 'Beta' };
        const { fixture, saved } = renderAgent(self, undefined, { existingAgents: [self, beta] });

        // Set a duplicate name on the form without blurring the Name input — the dialog save path (`emitAgentSave()`)
        // is the one under test, not the name-blur autosave.
        fixture.componentInstance.form.controls.name.setValue('beta');
        fixture.detectChanges();

        clickAdditionalSettings(fixture);

        expect(saved).toHaveLength(1);
        expect(saved[0].name).toBe('Alpha');
    });

    describe('voice settings and REALTIME_ENABLED', () => {
        const VOICE_API = '/api/realtime-agent-definitions/';

        function voiceRequests(): string[] {
            return TestBed.inject(HttpTestingController)
                .match((request) => request.url.startsWith(VOICE_API))
                .map((request) => `${request.request.method} ${request.request.url}`);
        }

        it('reads and writes the agent voice settings with voice on', () => {
            const { fixture, saved } = renderAgent(AGENT, 'http', {
                dialogResult: { ...DIALOG_RESULT, openai_config: 7 },
            });

            clickAdditionalSettings(fixture);
            const controller = TestBed.inject(HttpTestingController);
            controller.expectOne(`${VOICE_API}${AGENT.id}/`).flush(null, { status: 404, statusText: 'Not Found' });
            const create = controller.expectOne({ method: 'POST', url: VOICE_API });
            expect(create.request.body).toMatchObject({ agent_definition: AGENT.id, openai_config: 7 });
            create.flush({ ...NO_VOICE, openai_config: 7 });

            expect(saved).toHaveLength(1);
        });

        it('neither reads nor writes the agent voice settings with voice off, and still saves the agent', () => {
            const { fixture, opened, saved } = renderAgent(AGENT, 'http', {
                isRealtimeEnabled: false,
                dialogResult: { ...DIALOG_RESULT, openai_config: 7 },
            });

            clickAdditionalSettings(fixture);

            expect(voiceRequests()).toEqual([]);
            expect(opened).toHaveLength(1);
            expect(saved).toHaveLength(1);
            expect(saved[0]).toMatchObject({ id: AGENT.id });
        });

        it.each([
            { isRealtimeEnabled: true, shown: false },
            { isRealtimeEnabled: false, shown: true },
        ])(
            'shows Additional Settings without Voice read: $shown, when voice on is $isRealtimeEnabled',
            ({ isRealtimeEnabled, shown }) => {
                const { fixture } = renderAgent(AGENT, undefined, {
                    isRealtimeEnabled,
                    can: (resource) => resource !== ResourceCode.Voice,
                });

                const button = (fixture.nativeElement as HTMLElement).querySelector(
                    '[aria-label="Additional Settings"]'
                );
                expect(button !== null).toBe(shown);
            }
        );
    });
});
