import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, CUSTOM_ELEMENTS_SCHEMA, forwardRef, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ControlValueAccessor, NG_VALUE_ACCESSOR, ReactiveFormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import {
    AppSvgIconComponent,
    EntityAccessPanelComponent,
    HelpTooltipComponent,
    LlmModelSelectorComponent,
} from '@shared/components';
import { EnterBlurDirective, HasPermissionDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { FullLLMConfig, FullLLMConfigService, FullRealtimeConfigService } from '@shared/services';
import { of } from 'rxjs';

import { tourAnchorSelector } from '../../../../../../core/guided-tour';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../services/config';
import { ToastService } from '../../../../../../services/notifications';
import { CREATE_AGENT_TOUR_ANCHORS } from '../../../../../create-agent-tour/create-agent-tour-anchors';
import { AgentDefinition } from '../../../../models/agent-definition.model';
import { RealtimeAgentDefinitionsApiService } from '../../../../services/realtime-agent-definitions-api.service';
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

describe('AgentDetailComponent "Who has access" section', () => {
    function render(can: (resource: ResourceCode, action: ActionCode) => boolean): {
        fixture: ComponentFixture<AgentDetailComponent>;
        http: HttpTestingController;
    } {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                {
                    provide: PermissionsService,
                    useValue: { can, canAny: () => true, loadCatalog: () => of({ actions: [], resource_types: [] }) },
                },
            ],
        });
        // Only the access panel is real; the instructions list and the Surfaces panel stay unrendered.
        TestBed.overrideComponent(AgentDetailComponent, {
            set: {
                imports: [
                    ReactiveFormsModule,
                    EnterBlurDirective,
                    HasPermissionDirective,
                    LlmModelSelectorStubComponent,
                    AppSvgIconComponent,
                    EntityAccessPanelComponent,
                ],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const fixture = TestBed.createComponent(AgentDetailComponent);
        fixture.componentRef.setInput('agent', AGENT);
        fixture.detectChanges();
        return { fixture, http: TestBed.inject(HttpTestingController) };
    }

    function accessSection(fixture: ComponentFixture<AgentDetailComponent>): HTMLElement | null {
        return (fixture.nativeElement as HTMLElement).querySelector('#agent-section-access');
    }

    it('is not offered to a user who cannot read roles', () => {
        const { fixture } = render((resource) => resource !== ResourceCode.Roles);

        expect(accessSection(fixture)).toBeNull();
    });

    it('asks nothing until it is opened, then asks who has access to the agent', () => {
        const { fixture, http } = render(() => true);
        TestBed.tick();
        http.expectNone('/api/agent-definitions/3/role-access/');

        accessSection(fixture)!.querySelector<HTMLButtonElement>('.section__header')!.click();
        fixture.detectChanges();
        TestBed.tick();

        http.expectOne('/api/agent-definitions/3/role-access/');
    });
});

describe('AgentDetailComponent Additional Settings', () => {
    /** The role reads the LLM and voice configs the dialog lists; `roleCanEditAgents` is its Agents:Update. */
    function render(entityActions: ActionCode[] | undefined, roleCanEditAgents: boolean): HTMLElement {
        const can = (resource: ResourceCode, action: ActionCode) =>
            resource === ResourceCode.Agents && action === ActionCode.Update ? roleCanEditAgents : true;
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: PermissionsService, useValue: { can, canAny: () => true } },
            ],
        });
        TestBed.overrideComponent(AgentDetailComponent, {
            set: {
                imports: [
                    ReactiveFormsModule,
                    EnterBlurDirective,
                    HasPermissionDirective,
                    LlmModelSelectorStubComponent,
                    AppSvgIconComponent,
                ],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const fixture = TestBed.createComponent(AgentDetailComponent);
        fixture.componentRef.setInput('agent', { ...AGENT, entity_actions_allowed: entityActions });
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    // The dialog saves the agent and its realtime (voice) settings, which follow the agent: Edit on it.
    it.each<[string, ActionCode[] | undefined, boolean, boolean]>([
        ['the agent allows Edit, the role does not', [ActionCode.Read, ActionCode.Update], false, true],
        ['the agent allows only View, the role allows everything', [ActionCode.Read], true, false],
        ['the agent came without its actions: the role decides', undefined, true, true],
    ])('is offered when %s', (_case, entityActions, roleCanEditAgents, offered) => {
        const host = render(entityActions, roleCanEditAgents);

        expect(host.querySelector('[aria-label="Additional Settings"]') !== null).toBe(offered);
    });
});
