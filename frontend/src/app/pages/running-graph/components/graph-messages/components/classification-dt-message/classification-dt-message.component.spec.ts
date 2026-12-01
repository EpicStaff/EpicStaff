import { TestBed } from '@angular/core/testing';

import {
    ClassificationPromptMessageData,
    GraphMessage,
    MessageType,
} from '../../../../models/graph-session-message.model';
import { ClassificationDtMessageComponent } from './classification-dt-message.component';

const BASE_DATA: ClassificationPromptMessageData = {
    prompt_id: 'p1',
    prompt_text: 'classify this',
    raw_response: '{"label": "a"}',
    parsed_result: { label: 'a' },
    result_variable: 'variables.label',
    usage: { total_tokens: 12, total_cost_usd: 0.000015834 },
    message_type: MessageType.CLASSIFICATION_PROMPT,
};

function render(overrides: Partial<ClassificationPromptMessageData>): HTMLElement {
    TestBed.configureTestingModule({ imports: [ClassificationDtMessageComponent] });
    const fixture = TestBed.createComponent(ClassificationDtMessageComponent);
    const message: GraphMessage = {
        id: 1,
        session: 1,
        name: 'classification',
        execution_order: 1,
        created_at: '2026-10-01T00:00:00Z',
        message_data: { ...BASE_DATA, ...overrides },
        metadata: {},
    };
    fixture.componentRef.setInput('message', message);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

function text(element: HTMLElement): string {
    return (element.textContent ?? '').replace(/\s+/g, ' ');
}

describe('ClassificationDtMessageComponent prompt message', () => {
    it('shows a System One step with provider, model version, "State sent" and the cost', () => {
        const content = text(render({ provider: 'typesafe', model_version: 'jev-1.14.0' }));

        expect(content).toContain('System One');
        expect(content).toContain('typesafe · jev-1.14.0');
        expect(content).toContain('State sent');
        expect(content).toContain('$0.000015834');
        expect(content).not.toContain('LLM Classification');
    });

    it('shows an LLM step as before when there is no provider', () => {
        const content = text(render({}));

        expect(content).toContain('LLM Classification');
        expect(content).toContain('Prompt');
        expect(content).not.toContain('System One');
        expect(content).not.toContain('State sent');
    });

    it('treats a null provider like an LLM step', () => {
        const content = text(render({ provider: null, model_version: null }));

        expect(content).toContain('LLM Classification');
        expect(content).not.toContain('System One');
    });
});

describe('ClassificationDtMessageComponent LLM config and fallback', () => {
    const KEY_A = { id: 1, config_name: 'Key A', model: 'gpt-4o' };
    const KEY_B = { id: 2, config_name: 'Key B', model: 'claude-sonnet-4-5' };

    function providerLine(element: HTMLElement): string | null {
        return element.querySelector('.provider-line')?.textContent?.trim() ?? null;
    }

    function notices(element: HTMLElement): string[] {
        return Array.from(element.querySelectorAll('.llm-notice')).map((notice) => text(notice as HTMLElement).trim());
    }

    it('names the fallback, the failed primary and the error when the fallback answered', () => {
        const element = render({ llm_config: KEY_B, fallback: { primary: KEY_A, error_type: 'RateLimitError' } });

        expect(providerLine(element)).toBe('Key B · claude-sonnet-4-5');
        expect(notices(element)).toEqual([
            'Primary LLM "Key A" (gpt-4o) failed with RateLimitError. Switched to fallback "Key B" (claude-sonnet-4-5).',
        ]);
    });

    it('shows the warning about a fallback that was dropped before the run', () => {
        const warning = 'Fallback LLM config "B" is unavailable (SecretResolutionError) and was skipped.';

        const element = render({ llm_config: KEY_A, fallback_warning: warning });

        expect(notices(element)).toEqual([warning]);
    });

    it('renders an old message without the keys as before: no config line, no notice', () => {
        const element = render({});

        expect(providerLine(element)).toBeNull();
        expect(notices(element)).toEqual([]);
    });
});
