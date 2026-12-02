import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, CUSTOM_ELEMENTS_SCHEMA, forwardRef, input, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ControlValueAccessor, NG_VALUE_ACCESSOR, ReactiveFormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { AppSvgIconComponent, HelpTooltipComponent, LlmModelSelectorComponent } from '@shared/components';
import { EnterBlurDirective, HasPermissionDirective } from '@shared/directives';
import { VoiceDefaults } from '@shared/models';
import { FullLLMConfig, FullLLMConfigService, FullRealtimeConfigService } from '@shared/services';
import { of } from 'rxjs';

import { tourAnchorSelector } from '../../../../../../core/guided-tour';
import { ActiveOrgService } from '../../../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../../../services/auth/profile.service';
import { ToastService } from '../../../../../../services/notifications';
import { CREATE_AGENT_TOUR_ANCHORS } from '../../../../../create-agent-tour/create-agent-tour-anchors';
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
    group: null,
    description: '',
    instructions: '',
    instruction_list: [],
    llm_config: 1,
    fallback_llm_config: 2,
    fcm_llm_config: null,
    agent_definition_realtime_config_id: null,
    has_realtime_definition: false,
    default_surfaces: [],
    metadata: {},
    max_iter: 20,
    max_rpm: 10,
    max_execution_time: 60,
    cache: true,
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

function render(
    agent: AgentDefinition | null,
    isCreating = false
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
            { provide: FullRealtimeConfigService, useValue: {} },
            { provide: PermissionsService, useValue: { active: signal(null), can: () => true, canAny: () => true } },
            { provide: ToastService, useValue: {} },
            { provide: RealtimeAgentDefinitionsApiService, useValue: {} },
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
    const fixture = TestBed.createComponent(AgentDetailComponent);
    fixture.componentRef.setInput('agent', agent);
    fixture.componentRef.setInput('isCreating', isCreating);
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

// jsdom has no ResizeObserver; the selector's overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AgentDetailComponent fallback LLM', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('shows the saved fallback in its own selector', () => {
        const { fixture } = render(AGENT);

        expect(selectorTrigger(fixture, FALLBACK).textContent).toContain('claude-backup');
    });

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

    function typeName(fixture: ComponentFixture<AgentDetailComponent>, name: string): void {
        const input = fixture.nativeElement.querySelector('input[aria-label="Agent Name"]') as HTMLInputElement;
        input.value = name;
        input.dispatchEvent(new Event('input'));
        input.dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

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

    it('drops the draft name error when another agent is opened', () => {
        const { fixture } = render(null, true);
        fixture.componentInstance.requireName();
        fixture.detectChanges();

        fixture.componentRef.setInput('isCreating', false);
        fixture.componentRef.setInput('agent', { ...AGENT, id: 8 });
        fixture.detectChanges();
        const input = fixture.nativeElement.querySelector('input[aria-label="Agent Name"]') as HTMLInputElement;
        input.value = '';
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        expect(fixture.nativeElement.querySelector('.field__error')).toBeNull();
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

describe('AgentDetailComponent Create Agent tour anchors', () => {
    function render(inputs: { agent: AgentDefinition | null; isCreating: boolean }): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
            ],
        });
        // The form is under test; the instructions list and the Surfaces panel stay unrendered custom elements.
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
        fixture.componentRef.setInput('agent', inputs.agent);
        fixture.componentRef.setInput('isCreating', inputs.isCreating);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function labelOf(host: HTMLElement, anchor: string): string | undefined {
        return host.querySelector(tourAnchorSelector(anchor))?.querySelector('label')?.textContent?.trim();
    }

    it('marks the name field of a draft', () => {
        const host = render({ agent: null, isCreating: true });

        expect(labelOf(host, CREATE_AGENT_TOUR_ANCHORS.agentName)).toContain('Agent Name');
    });

    it('puts the cursor in the name field when creating', async () => {
        const host = render({ agent: null, isCreating: true });
        await new Promise((resolve) => setTimeout(resolve));

        expect(document.activeElement).toBe(host.querySelector('input[aria-label="Agent Name"]'));
    });

    it("leaves a saved agent's name field unmarked: the tour must not take it for the draft's", () => {
        const host = render({ agent: AGENT, isCreating: false });

        expect(host.querySelector(tourAnchorSelector(CREATE_AGENT_TOUR_ANCHORS.agentName))).toBeNull();
    });

    it("marks a saved agent's model, instructions and Surfaces", () => {
        const host = render({ agent: AGENT, isCreating: false });

        expect(labelOf(host, CREATE_AGENT_TOUR_ANCHORS.llmConfig)).toContain('Model configuration');
        expect(labelOf(host, CREATE_AGENT_TOUR_ANCHORS.instructions)).toContain('Instructions');
        expect(host.querySelector(tourAnchorSelector(CREATE_AGENT_TOUR_ANCHORS.surfaces))?.textContent).toContain(
            'Surfaces'
        );
    });
});

describe('AgentDetailComponent LLMs of a new agent', () => {
    /** Whether the draft reported unsaved edits last; the defaults arriving must not make it so. */
    let reportedUnsaved: boolean | undefined;

    beforeEach(() => {
        reportedUnsaved = undefined;
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    });
    afterEach(() => vi.unstubAllGlobals());

    /**
     * A draft in org 1, whose default agent LLM is `gemini-extra`, with `mine` as my LLM config per org and `myFallback`
     * as my fallback LLM config per org.
     */
    function renderDraft(
        mine: Record<string, number>,
        myFallback: Record<string, number> = {}
    ): ComponentFixture<AgentDetailComponent> {
        TestBed.overrideProvider(ActiveOrgService, { useValue: { activeOrgId: signal(1) } });
        TestBed.overrideProvider(ProfileService, {
            useValue: {
                currentUserSignal: signal({
                    id: 7,
                    preferences: { ai: { agent_llm_config_id: mine, agent_fallback_llm_config_id: myFallback } },
                }),
            },
        });
        const { fixture } = render(null, true);
        fixture.componentInstance.dirtyChange.subscribe((unsaved) => (reportedUnsaved = unsaved));
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith('/default-models/'))
            .flush({ agent_llm_config: 3 });
        fixture.detectChanges();
        return fixture;
    }

    it('new agent preselects my LLM config in the active org', () => {
        const fixture = renderDraft({ '1': 2, '2': 1 });

        expect(selectorTrigger(fixture, PRIMARY).textContent).toContain('claude-backup');
    });

    it('falls back to the org default when mine was deleted', () => {
        const fixture = renderDraft({ '1': 99 });

        expect(selectorTrigger(fixture, PRIMARY).textContent).toContain('gemini-extra');
    });

    it('new agent preselects my fallback LLM in the active org, with nothing unsaved', () => {
        // The LLM comes from the org's default models, so both arrive after the draft opened.
        const fixture = renderDraft({}, { '1': 1, '2': 2 });

        expect(selectorTrigger(fixture, FALLBACK).textContent).toContain('gpt-primary');
        expect(reportedUnsaved).toBe(false);
    });
});

describe('AgentDetailComponent LLM defaults arriving after the user picked', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** My LLM preferences in org 1; setting it again stands for a profile reload bringing new ones. */
    function preferencesOf(mine: Record<string, number>, myFallback: Record<string, number> = {}): object {
        return { id: 7, preferences: { ai: { agent_llm_config_id: mine, agent_fallback_llm_config_id: myFallback } } };
    }

    /** A draft in org 1 whose org default LLM has not arrived yet. */
    function renderDraft(currentUser: WritableSignal<object>): {
        fixture: ComponentFixture<AgentDetailComponent>;
        overlay: HTMLElement;
    } {
        TestBed.overrideProvider(ActiveOrgService, { useValue: { activeOrgId: signal(1) } });
        TestBed.overrideProvider(ProfileService, { useValue: { currentUserSignal: currentUser } });
        const { fixture, overlay } = render(null, true);
        return { fixture, overlay };
    }

    function orgDefaultArrives(fixture: ComponentFixture<AgentDetailComponent>, configId: number): void {
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith('/default-models/'))
            .flush({ agent_llm_config: configId });
        fixture.detectChanges();
    }

    function shown(fixture: ComponentFixture<AgentDetailComponent>): { primary: string; fallback: string } {
        return {
            primary: selectorTrigger(fixture, PRIMARY).textContent!.trim(),
            fallback: selectorTrigger(fixture, FALLBACK).textContent!.trim(),
        };
    }

    it('keeps the LLM the user picked and gives the fallback default beside it', () => {
        const { fixture, overlay } = renderDraft(signal(preferencesOf({}, { '1': 2 })));
        pickOption(fixture, overlay, PRIMARY, 'gpt-primary');

        orgDefaultArrives(fixture, 3);

        expect(shown(fixture)).toEqual({ primary: 'gpt-primary', fallback: 'claude-backup' });
    });

    it('gives no fallback equal to the LLM the user picked', () => {
        const { fixture, overlay } = renderDraft(signal(preferencesOf({}, { '1': 1 })));
        pickOption(fixture, overlay, PRIMARY, 'gpt-primary');

        orgDefaultArrives(fixture, 3);

        expect(shown(fixture)).toEqual({ primary: 'gpt-primary', fallback: 'No fallback' });
    });

    it('gives no fallback when the user cleared the LLM', () => {
        const { fixture, overlay } = renderDraft(signal(preferencesOf({}, { '1': 2 })));
        pickOption(fixture, overlay, PRIMARY, 'gpt-primary');
        clearSelection(fixture, overlay, PRIMARY);

        orgDefaultArrives(fixture, 3);

        expect(shown(fixture)).toEqual({ primary: 'Select LLM model', fallback: 'No fallback' });
    });

    it('a fallback the user picked does not also become the LLM when my default changes', () => {
        const currentUser = signal(preferencesOf({ '1': 1 }));
        const { fixture, overlay } = renderDraft(currentUser);
        orgDefaultArrives(fixture, 1);
        pickOption(fixture, overlay, FALLBACK, 'gemini-extra');

        currentUser.set(preferencesOf({ '1': 3 }));
        fixture.detectChanges();

        expect(shown(fixture)).toEqual({ primary: 'gpt-primary', fallback: 'gemini-extra' });
    });

    it('keeps the fallback the user picked when my fallback arrives', () => {
        const currentUser = signal(preferencesOf({ '1': 1 }));
        const { fixture, overlay } = renderDraft(currentUser);
        orgDefaultArrives(fixture, 1);
        pickOption(fixture, overlay, FALLBACK, 'gemini-extra');

        currentUser.set(preferencesOf({ '1': 1 }, { '1': 2 }));
        fixture.detectChanges();

        expect(shown(fixture).fallback).toBe('gemini-extra');
    });
});

describe('AgentDetailComponent existing agent with new-agent defaults set', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** `AGENT` opened in org 1, where my LLM preferences and agent limits differ from the agent's own. */
    function renderAgent(): {
        fixture: ComponentFixture<AgentDetailComponent>;
        saved: AgentSavePayload[];
        overlay: HTMLElement;
        reportedUnsaved: () => boolean | undefined;
    } {
        TestBed.overrideProvider(ActiveOrgService, { useValue: { activeOrgId: signal(1) } });
        TestBed.overrideProvider(ProfileService, {
            useValue: {
                currentUserSignal: signal({
                    id: 7,
                    preferences: {
                        ai: { agent_llm_config_id: { '1': 3 }, agent_fallback_llm_config_id: { '1': 1 } },
                        agents: { max_iter: 50, tool_timeout: 900 },
                    },
                }),
            },
        });
        const { fixture, saved, overlay } = render(AGENT);
        const reported: boolean[] = [];
        fixture.componentInstance.dirtyChange.subscribe((unsaved) => reported.push(unsaved));
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith('/default-models/'))
            .flush({ agent_llm_config: 3 });
        fixture.detectChanges();
        return { fixture, saved, overlay, reportedUnsaved: () => reported.at(-1) };
    }

    it('keeps its own LLMs as the defaults arrive, with nothing unsaved', () => {
        const { fixture, saved, reportedUnsaved } = renderAgent();

        expect(selectorTrigger(fixture, PRIMARY).textContent).toContain('gpt-primary');
        expect(selectorTrigger(fixture, FALLBACK).textContent).toContain('claude-backup');
        expect(reportedUnsaved()).not.toBe(true);
        expect(saved).toEqual([]);
    });

    it('saves its own limits, not the ones new agents start with', () => {
        const { fixture, saved, overlay } = renderAgent();

        pickOption(fixture, overlay, FALLBACK, 'gemini-extra');

        expect(saved).toHaveLength(1);
        expect(saved[0]).toMatchObject({ llm_config: 1, fallback_llm_config: 3, max_iter: 20, tool_timeout: 300 });
    });
});

describe('AgentDetailComponent voice settings with voice defaults set', () => {
    const REALTIME_URL = `realtime-agent-definitions/${AGENT.id}/`;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /**
     * `AGENT` in org 1 with my voice defaults set (`myVoice` overrides some); its realtime settings load as `existing`,
     * and its Additional Settings dialog is saved with an OpenAI config and the voice "echo". Returns what the dialog
     * opened with.
     */
    function saveVoiceSettings(
        existing: RealtimeAgentDefinition | null | 'load fails',
        myVoice: Partial<VoiceDefaults> = {}
    ): {
        http: HttpTestingController;
        openedWith: AgentAdditionalSettingsData[];
    } {
        const openedWith: AgentAdditionalSettingsData[] = [];
        const result: AgentAdditionalSettingsResult = {
            fcm_llm_config: null,
            openai_config: 5,
            elevenlabs_config: null,
            gemini_config: null,
            voice: 'echo',
            max_iter: AGENT.max_iter,
            max_rpm: AGENT.max_rpm,
            max_execution_time: AGENT.max_execution_time,
            max_retry_limit: AGENT.max_retry_limit,
            cache: AGENT.cache,
            max_tool_calls: AGENT.max_tool_calls,
            tool_timeout: AGENT.tool_timeout,
            max_consecutive_failures: AGENT.max_consecutive_failures,
            schema_max_retries: AGENT.schema_max_retries,
        };
        TestBed.overrideProvider(ActiveOrgService, { useValue: { activeOrgId: signal(1) } });
        TestBed.overrideProvider(ProfileService, {
            useValue: {
                currentUserSignal: signal({
                    id: 7,
                    preferences: {
                        voice: {
                            provider: 'gemini',
                            voice_by_provider: { gemini: 'Kore' },
                            language: 'uk',
                            stop_prompt: 'halt',
                            ...myVoice,
                        },
                    },
                }),
            },
        });
        TestBed.overrideProvider(RealtimeAgentDefinitionsApiService, {
            useFactory: () => new RealtimeAgentDefinitionsApiService(),
        });
        TestBed.overrideProvider(Dialog, {
            useValue: {
                open: (_component: unknown, config: { data: AgentAdditionalSettingsData }) => {
                    openedWith.push(config.data);
                    return { closed: of(result) };
                },
            },
        });
        const { fixture } = render(AGENT);
        const http = TestBed.inject(HttpTestingController);
        http.expectOne((request) => request.url.endsWith('/default-models/')).flush({ agent_llm_config: 3 });

        fixture.nativeElement.querySelector('button[aria-label="Additional Settings"]').click();
        const read = http.expectOne((request) => request.method === 'GET' && request.url.endsWith(REALTIME_URL));
        if (existing === null) read.flush(null, { status: 404, statusText: 'Not Found' });
        else if (existing === 'load fails') read.flush(null, { status: 500, statusText: 'Server Error' });
        else read.flush(existing);
        return { http, openedWith };
    }

    it('new realtime settings are created with my language and stop word', () => {
        const { http, openedWith } = saveVoiceSettings(null);

        expect(openedWith[0].newVoiceSettings).toBe(true);
        const create = http.expectOne((request) => request.method === 'POST');
        expect(create.request.body).toMatchObject({
            agent_definition: AGENT.id,
            language: 'uk',
            stop_prompt: 'halt',
            openai_config: 5,
            voice: 'echo',
        });
    });

    it('new realtime settings leave out a language and stop word I set no default for', () => {
        const { http } = saveVoiceSettings(null, { language: null, stop_prompt: null });

        const create = http.expectOne((request) => request.method === 'POST');
        expect(create.request.body).not.toHaveProperty('language');
        expect(create.request.body).not.toHaveProperty('stop_prompt');
    });

    it('a failed load of the realtime settings opens the dialog without my voice settings', () => {
        const { http, openedWith } = saveVoiceSettings('load fails');

        expect(openedWith[0].newVoiceSettings).toBe(false);
        const create = http.expectOne((request) => request.method === 'POST');
        expect(create.request.body).not.toHaveProperty('language');
        expect(create.request.body).not.toHaveProperty('stop_prompt');
    });

    it('existing realtime settings keep their language and stop word', () => {
        const { http, openedWith } = saveVoiceSettings({
            agent_definition: AGENT.id,
            openai_config: 5,
            elevenlabs_config: null,
            gemini_config: null,
            voice: 'alloy',
            wake_word: null,
            stop_prompt: 'stop',
            language: null,
            voice_recognition_prompt: null,
        });

        expect(openedWith[0].newVoiceSettings).toBe(false);
        const update = http.expectOne((request) => request.method === 'PATCH');
        expect(update.request.body).toMatchObject({ voice: 'echo' });
        expect(update.request.body).not.toHaveProperty('language');
        expect(update.request.body).not.toHaveProperty('stop_prompt');
    });
});
