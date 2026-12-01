import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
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

function render(): { fixture: ComponentFixture<AppGraphRagParametersComponent>; host: HTMLElement } {
    TestBed.overrideComponent(AppGraphRagParametersComponent, {
        remove: { imports: [JsonEditorComponent] },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(AppGraphRagParametersComponent);
    fixture.componentRef.setInput('indexConfig', INDEX_CONFIG);
    fixture.detectChanges();
    return { fixture, host: fixture.nativeElement as HTMLElement };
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

function errorTexts(host: HTMLElement): string[] {
    return Array.from(host.querySelectorAll('.validation-errors__item')).map(
        (element) => element.textContent?.trim() ?? ''
    );
}

describe('AppGraphRagParametersComponent chunk overlap limit', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('rejects an overlap above half of the chunk size and says why', () => {
        const { fixture, host } = render();

        type(fixture, 'Chunk Overlap', 601);

        expect(fixture.componentInstance.form.valid).toBe(false);
        expect(errorTexts(host)).toEqual(['Must be at most half of the chunk size (600).']);
    });

    it('accepts an overlap of exactly half of the chunk size', () => {
        const { fixture, host } = render();

        type(fixture, 'Chunk Overlap', 600);

        expect(fixture.componentInstance.form.valid).toBe(true);
        expect(errorTexts(host)).toEqual([]);
    });

    it('shows the error on the overlap when the user lowers the chunk size', () => {
        const { fixture, host } = render();

        type(fixture, 'Chunk Size', 150);

        expect(fixture.componentInstance.form.valid).toBe(false);
        expect(errorTexts(host)).toEqual(['Must be at most half of the chunk size (75).']);
    });

    it('rejects a size and overlap pasted into the JSON editor that break the limit', () => {
        const { fixture } = render();

        fixture.componentInstance.onJsonChange(JSON.stringify({ chunk_size: 400, chunk_overlap: 300 }));

        expect(fixture.componentInstance.form.valid).toBe(false);
    });
});
