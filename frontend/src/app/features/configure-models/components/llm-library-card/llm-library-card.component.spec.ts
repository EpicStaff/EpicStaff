import { TestBed } from '@angular/core/testing';
import { LlmLibraryModel, ModelTypes } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { LlmLibraryCardComponent } from './llm-library-card.component';

const MODEL: LlmLibraryModel = {
    id: 7,
    customName: 'gpt-4.1-chat',
    modelName: 'gpt-4.1',
    tags: [],
    temperature: 0.7,
    usedByCount: null,
    configType: ModelTypes.LLM,
    needsReview: false,
    reviewReasons: [],
};

// The names show their full text in a tooltip when cut, which watches their size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('LlmLibraryCardComponent', () => {
    it.each([
        { canWrite: true, shown: true },
        { canWrite: false, shown: false },
    ])('offers edit and delete only when the user can write configurations ($canWrite)', ({ canWrite, shown }) => {
        TestBed.configureTestingModule({
            providers: [{ provide: PermissionsService, useValue: { can: () => canWrite } }],
        });
        const fixture = TestBed.createComponent(LlmLibraryCardComponent);
        fixture.componentRef.setInput('model', MODEL);
        fixture.detectChanges();
        const host = fixture.nativeElement as HTMLElement;

        expect(host.querySelector(`[aria-label="Edit ${MODEL.customName}"]`) !== null).toBe(shown);
        expect(host.querySelector(`[aria-label="Delete ${MODEL.customName}"]`) !== null).toBe(shown);
    });
});
