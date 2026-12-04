import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { JsonEditorComponent } from '@shared/components';

import { GraphRagIndexConfig } from '../../../models/graph-rag.model';
import { AppGraphRagParametersComponent } from './index-parameters.component';

const INDEX_CONFIG: GraphRagIndexConfig = {
    id: 1,
    file_type: 'text',
    chunk_size: 1200,
    chunk_overlap: 100,
    chunk_strategy: 'tokens',
    entity_types: ['person'],
    max_gleanings: 1,
    max_cluster_size: 10,
};

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function render(): ComponentFixture<AppGraphRagParametersComponent> {
    TestBed.overrideComponent(AppGraphRagParametersComponent, {
        remove: { imports: [JsonEditorComponent] },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(AppGraphRagParametersComponent);
    fixture.componentRef.setInput('indexConfig', INDEX_CONFIG);
    fixture.detectChanges();
    return fixture;
}

function type(fixture: ComponentFixture<AppGraphRagParametersComponent>, ariaLabel: string, value: number): void {
    const input = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
        `input[aria-label="${ariaLabel}"]`
    )!;
    input.value = String(value);
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    fixture.detectChanges();
}

describe('AppGraphRagParametersComponent chunk overlap limit', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('rejects an overlap above half of the chunk size typed or pasted into the JSON editor', () => {
        const fixture = render();

        type(fixture, 'Chunk Overlap', 601);
        expect(fixture.componentInstance.form.valid).toBe(false);

        type(fixture, 'Chunk Overlap', 600);
        expect(fixture.componentInstance.form.valid).toBe(true);

        fixture.debugElement
            .query(By.css('app-json-editor'))
            .triggerEventHandler('jsonChange', JSON.stringify({ chunk_size: 400, chunk_overlap: 300 }));
        fixture.detectChanges();

        expect(fixture.componentInstance.form.valid).toBe(false);
    });
});
