import { NO_ERRORS_SCHEMA, Signal, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { EmbeddingConfigsService, LLMConfigService } from '@shared/services';
import { EMPTY } from 'rxjs';

import { GuidedTourService } from '../../../../../../../core/guided-tour';
import { ToastService } from '../../../../../../../services/notifications';
import { CREATE_KNOWLEDGE_TOUR_KEY } from '../../../../../../create-knowledge-tour/create-knowledge-tour.definition';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from '../../../../../../create-knowledge-tour/create-knowledge-tour-anchors';
import { CollectionStatus, CreateCollectionDtoResponse } from '../../../../../models/collection.model';
import { StepSelectRagComponent } from './step-select-rag.component';

const COLLECTION: CreateCollectionDtoResponse = {
    collection_id: 7,
    collection_name: 'CoreStack',
    description: null,
    status: CollectionStatus.EMPTY,
    document_count: 0,
    rag_configurations: [],
    created_at: '2026-03-12T13:28:23Z',
    updated_at: '2026-03-12T13:28:23Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

/** The only two bits of the GuidedTourService the component reads. */
interface TourStub {
    activeTour: Signal<{ key: string } | null>;
    activeStepId: Signal<string | null>;
}

function render(tour: TourStub): ComponentFixture<StepSelectRagComponent> {
    TestBed.configureTestingModule({
        providers: [
            { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            { provide: EmbeddingConfigsService, useValue: { getEmbeddingConfigs: () => EMPTY } },
            { provide: LLMConfigService, useValue: { getAllConfigsLLM: () => EMPTY } },
            { provide: GuidedTourService, useValue: tour },
        ],
    });
    TestBed.overrideComponent(StepSelectRagComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(StepSelectRagComponent);
    fixture.componentRef.setInput('collection', COLLECTION);
    fixture.detectChanges();
    return fixture;
}

/** The template renders one app-rag-type per RAG_TYPES entry, in RAG_TYPES order (naive, graph, hybrid). */
function cardByValue(
    fixture: ComponentFixture<StepSelectRagComponent>,
    value: 'naive' | 'graph' | 'hybrid'
): HTMLElement {
    const cards = fixture.nativeElement.querySelectorAll('app-rag-type');
    const index = ['naive', 'graph', 'hybrid'].indexOf(value);
    return cards[index] as HTMLElement;
}

describe('StepSelectRagComponent — Naive-only lock during the Create Knowledge tour', () => {
    let activeTour: WritableSignal<{ key: string } | null>;
    let activeStepId: WritableSignal<string | null>;

    beforeEach(() => {
        activeTour = signal<{ key: string } | null>(null);
        activeStepId = signal<string | null>(null);
    });

    it('locks Graph and Hybrid while the tour is on wizard-rag-naive — only Naive changes selectedRag()', () => {
        activeTour.set({ key: CREATE_KNOWLEDGE_TOUR_KEY });
        activeStepId.set('wizard-rag-naive');
        const fixture = render({ activeTour, activeStepId });
        const component = fixture.componentInstance;

        cardByValue(fixture, 'graph').click();
        cardByValue(fixture, 'hybrid').click();
        expect(component.selectedRag()).toBeNull();

        cardByValue(fixture, 'naive').click();
        expect(component.selectedRag()).toBe('naive');
    });

    it.each(['wizard-rag-embedder', 'wizard-next-to-configure'])('keeps the lock on the %s step as well', (stepId) => {
        activeTour.set({ key: CREATE_KNOWLEDGE_TOUR_KEY });
        activeStepId.set(stepId);
        const fixture = render({ activeTour, activeStepId });

        cardByValue(fixture, 'graph').click();

        expect(fixture.componentInstance.selectedRag()).toBeNull();
    });

    it('with no tour running, every non-intrinsically-disabled card picks its RAG', () => {
        const fixture = render({ activeTour, activeStepId });
        const component = fixture.componentInstance;

        cardByValue(fixture, 'naive').click();
        expect(component.selectedRag()).toBe('naive');

        cardByValue(fixture, 'graph').click();
        expect(component.selectedRag()).toBe('graph');

        // Hybrid carries `disabled: true` in RAG_TYPES, so the lock is incidental here — selection does not change.
        cardByValue(fixture, 'hybrid').click();
        expect(component.selectedRag()).toBe('graph');
    });

    it('with the tour on a different step, the lock does not apply', () => {
        activeTour.set({ key: CREATE_KNOWLEDGE_TOUR_KEY });
        activeStepId.set('wizard-configure-files');
        const fixture = render({ activeTour, activeStepId });

        cardByValue(fixture, 'graph').click();

        expect(fixture.componentInstance.selectedRag()).toBe('graph');
    });

    it('binds the Naive card to the wizardNaiveRagCard tour anchor', () => {
        const fixture = render({ activeTour, activeStepId });

        const naive = cardByValue(fixture, 'naive');
        const graph = cardByValue(fixture, 'graph');

        expect(naive.getAttribute('data-tour')).toBe(CREATE_KNOWLEDGE_TOUR_ANCHORS.wizardNaiveRagCard);
        expect(graph.getAttribute('data-tour')).toBeNull();
    });
});
