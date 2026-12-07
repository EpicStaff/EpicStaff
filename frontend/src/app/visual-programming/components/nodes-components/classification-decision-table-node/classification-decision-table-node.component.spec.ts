import { getDebugNode, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { NodeType } from '@shared/models';
import { LlmConfigStorageService, SystemOneConfigStorageService } from '@shared/services';
import { of } from 'rxjs';

import { PromptConfig } from '../../../core/models/classification-decision-table.model';
import { ClassificationDecisionTableNodeModel } from '../../../core/models/node.model';
import { FlowService } from '../../../services/flow.service';
import { FlowReadOnlyService } from '../../../services/flow-readonly.service';
import { FlowSettingsService } from '../../../services/flow-settings.service';
import { ClassificationDecisionTableNodeComponent } from './classification-decision-table-node.component';

// A config that is missing or deleted fails the next save; the node header is where the user learns it.
describe('ClassificationDecisionTableNodeComponent missing config warning', () => {
    const systemOneConfigs = signal<{ id: number }[]>([]);
    const systemOneLoaded = signal(false);

    function llmPrompt(llmConfig: number | null): PromptConfig {
        return {
            prompt_text: 'Classify',
            llm_config: llmConfig,
            output_schema: null,
            result_variable: 'category',
            variable_mappings: {},
        };
    }

    function systemOnePrompt(config: number | null): PromptConfig {
        return { ...llmPrompt(null), kind: 'system_one', system_one_config: config };
    }

    beforeEach(() => {
        systemOneConfigs.set([{ id: 7 }]);
        systemOneLoaded.set(true);
        TestBed.configureTestingModule({
            providers: [
                { provide: FlowService, useValue: {} },
                { provide: FlowReadOnlyService, useValue: { isReadOnly: signal(false) } },
                { provide: FlowSettingsService, useValue: {} },
                {
                    provide: LlmConfigStorageService,
                    useValue: {
                        getAllConfigs: () => of([]),
                        configs: signal([{ id: 2 }]),
                        isConfigsLoaded: signal(true),
                    },
                },
                {
                    provide: SystemOneConfigStorageService,
                    useValue: {
                        getAllConfigs: () => of([]),
                        configs: systemOneConfigs,
                        isConfigsLoaded: systemOneLoaded,
                    },
                },
            ],
        });
    });

    /** The header badge's tooltip, or null when the header shows no badge. */
    function headerWarning(prompts: Record<string, PromptConfig>, fallbackLlmConfig: number | null): string | null {
        const fixture = TestBed.createComponent(ClassificationDecisionTableNodeComponent);
        fixture.componentRef.setInput('node', {
            id: 'classification',
            type: NodeType.CLASSIFICATION_TABLE,
            node_name: 'Route',
            ports: [],
            size: { width: 330, height: 120 },
            data: {
                table: {
                    prompts,
                    condition_groups: [],
                    default_llm_config: null,
                    fallback_llm_config: fallbackLlmConfig,
                },
            },
        } as unknown as ClassificationDecisionTableNodeModel);
        fixture.detectChanges();
        const badge = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(
            '.decision-table__header .node-badge'
        );
        return badge ? getDebugNode(badge)!.injector.get(MatTooltip).message : null;
    }

    it.each([
        {
            case: 'a System One entry with no config',
            prompt: () => systemOnePrompt(null),
            fallback: null,
            loaded: true,
            warns: true,
        },
        {
            case: 'a System One entry whose config exists',
            prompt: () => systemOnePrompt(7),
            fallback: null,
            loaded: true,
            warns: false,
        },
        {
            case: 'a System One entry whose config was deleted',
            prompt: () => systemOnePrompt(8),
            fallback: null,
            loaded: true,
            warns: true,
        },
        {
            case: 'a System One config before the configs have loaded',
            prompt: () => systemOnePrompt(8),
            fallback: null,
            loaded: false,
            warns: false,
        },
        {
            case: 'an LLM prompt with no LLM config',
            prompt: () => llmPrompt(null),
            fallback: null,
            loaded: true,
            warns: true,
        },
        {
            case: 'an LLM prompt with no fallback LLM',
            prompt: () => llmPrompt(2),
            fallback: null,
            loaded: true,
            warns: false,
        },
        {
            case: 'a fallback LLM that exists',
            prompt: () => llmPrompt(2),
            fallback: 2,
            loaded: true,
            warns: false,
        },
        {
            case: 'a fallback LLM that was deleted',
            prompt: () => llmPrompt(2),
            fallback: 99,
            loaded: true,
            warns: true,
        },
    ])('warns only about a config that is missing: $case', ({ prompt, fallback, loaded, warns }) => {
        systemOneLoaded.set(loaded);
        if (!loaded) systemOneConfigs.set([]);

        expect(headerWarning({ check: prompt() }, fallback) !== null).toBe(warns);
    });
});
