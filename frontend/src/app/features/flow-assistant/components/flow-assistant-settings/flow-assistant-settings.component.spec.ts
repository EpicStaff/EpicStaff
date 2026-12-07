import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { GetDefaultModelsResponse, GetLlmConfigRequest } from '@shared/models';
import { LlmConfigStorageService } from '@shared/services';
import { of } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { FlowAssistantService } from '../../flow-assistant.service';
import { FlowAssistantConfig } from '../../models/flow-assistant.model';
import { FlowAssistantSettingsComponent } from './flow-assistant-settings.component';

/*
 * The Flow Assistant's model select offers "Use Default", which runs with the organization's default Flow
 * Assistant model. The default models come from the backend through `HttpTestingController`.
 */

const LLM_CONFIGS = [
    { id: 4, custom_name: 'Claude assistant', model_name: 'claude-sonnet-4' },
    { id: 5, custom_name: 'GPT writer', model_name: 'gpt-4.1' },
] as GetLlmConfigRequest[];

function defaultModels(flowAssistantDefault: number | null): GetDefaultModelsResponse {
    return {
        id: 1,
        agent_llm_config: null,
        flow_assistant_llm_config: flowAssistantDefault,
        cdt_llm_config: null,
        embedding_config: null,
        voice_llm_config: null,
        transcription_llm_config: null,
    };
}

function render(
    savedLlmConfig: number | null,
    flowAssistantDefault: number | null
): ComponentFixture<FlowAssistantSettingsComponent> {
    const config: FlowAssistantConfig = {
        id: 1,
        llm_config: savedLlmConfig,
        system_prompt_preview: '',
        updated_at: '2026-11-30T10:00:00Z',
    };
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: LlmConfigStorageService, useValue: { getAllConfigs: () => of(LLM_CONFIGS) } },
            {
                provide: FlowAssistantService,
                useValue: { config: signal(config), currentGraphId: signal(1), updateConfig: () => undefined },
            },
        ],
    });
    const fixture = TestBed.createComponent(FlowAssistantSettingsComponent);
    fixture.detectChanges();
    TestBed.inject(HttpTestingController).expectOne('/api/default-models/').flush(defaultModels(flowAssistantDefault));
    fixture.detectChanges();
    return fixture;
}

function modelSelect(fixture: ComponentFixture<FlowAssistantSettingsComponent>): HTMLSelectElement {
    return fixture.nativeElement.querySelector('select#llm-config-select');
}

const NO_DEFAULT_HINT = 'No default Flow Assistant LLM is set. Set one in Settings > AI Models.';

describe('FlowAssistantSettingsComponent default model option', () => {
    it("offers the organization's default by its model and name", () => {
        const fixture = render(5, 4);

        const option = modelSelect(fixture).options[0];
        expect(option.textContent?.trim()).toBe('Use Default · claude-sonnet-4 (Claude assistant)');
        expect(option.disabled).toBe(false);
        expect(fixture.nativeElement.textContent).not.toContain(NO_DEFAULT_HINT);
    });

    it('disables the default and says where to set one while the organization has none', () => {
        const fixture = render(5, null);

        const option = modelSelect(fixture).options[0];
        expect(option.textContent?.trim()).toBe('Use Default');
        expect(option.disabled).toBe(true);
        expect(fixture.nativeElement.textContent).toContain(NO_DEFAULT_HINT);
    });

    it('still shows a config saved on the default as selected while the organization has none', () => {
        const fixture = render(null, null);

        const selected = modelSelect(fixture).selectedOptions[0];
        expect(selected.textContent?.trim()).toBe('Use Default');
        expect(selected.disabled).toBe(false);
        expect(fixture.nativeElement.textContent).toContain(NO_DEFAULT_HINT);
    });
});
