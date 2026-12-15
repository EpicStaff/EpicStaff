import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FullLLMConfig, FullRealtimeConfig } from '@shared/services';

import { LlmModelItemComponent } from './llm-model-item.component';

const NEEDS_REVIEW = {
    id: 1,
    custom_name: 'Support bot',
    modelDetails: { name: 'gpt-4o' },
    providerDetails: null,
    needs_review: true,
    review_reasons: ['Model was removed from the catalog', 'Setting "top_k" is no longer supported'],
} as unknown as FullLLMConfig;

const REVIEWED = { ...NEEDS_REVIEW, needs_review: false, review_reasons: [] } as FullLLMConfig;

// Realtime configs carry no review state at all.
const REALTIME = {
    id: 3,
    custom_name: 'Voice',
    modelDetails: { name: 'gpt-realtime' },
    providerDetails: null,
} as unknown as FullRealtimeConfig;

// jsdom has no ResizeObserver; the row's overflow tooltip only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

function render(config: FullLLMConfig | FullRealtimeConfig): ComponentFixture<LlmModelItemComponent> {
    const fixture = TestBed.createComponent(LlmModelItemComponent);
    fixture.componentRef.setInput('config', config);
    fixture.detectChanges();
    return fixture;
}

function row(fixture: ComponentFixture<LlmModelItemComponent>): HTMLButtonElement {
    return fixture.nativeElement.querySelector('button.model-item');
}

describe('LlmModelItemComponent review state', () => {
    it('flags a config that needs review and gives its reasons in the row text for screen readers', () => {
        const button = row(render(NEEDS_REVIEW));

        expect(button.querySelector('.review-icon')).not.toBeNull();
        expect(button.classList).toContain('needs-review');
        expect(button.textContent).toContain('Model was removed from the catalog');
        expect(button.textContent).toContain('Setting "top_k" is no longer supported');
    });

    it.each([
        { case: 'an LLM config that needs no review', config: REVIEWED },
        { case: 'a realtime config', config: REALTIME },
    ])('does not flag $case', ({ config }) => {
        const button = row(render(config));

        expect(button.querySelector('.review-icon')).toBeNull();
        expect(button.classList).not.toContain('needs-review');
    });

    it('still lets the user pick a config that needs review', () => {
        const fixture = render(NEEDS_REVIEW);
        const picked: unknown[] = [];
        fixture.componentInstance.selected.subscribe((config) => picked.push(config));

        row(fixture).click();

        expect(picked).toEqual([NEEDS_REVIEW]);
    });
});
