import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormGroup } from '@angular/forms';

import { TokenStrategyModel } from '../../../../../models/strategy.model';
import { TokenFormComponent } from './token-form.component';

const OVERLAP_ERROR = 'Must be at most half of the chunk size';

function render(params: TokenStrategyModel): {
    fixture: ComponentFixture<TokenFormComponent>;
    parentForm: FormGroup;
    host: HTMLElement;
} {
    const fixture = TestBed.createComponent(TokenFormComponent);
    const parentForm = new FormGroup({});
    fixture.componentRef.setInput('parentForm', parentForm);
    fixture.componentRef.setInput('params', params);
    fixture.detectChanges();
    return { fixture, parentForm, host: fixture.nativeElement as HTMLElement };
}

function type(fixture: ComponentFixture<TokenFormComponent>, ariaLabel: string, value: number): void {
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

describe('TokenFormComponent chunk overlap limit', () => {
    it('rejects an overlap above half of the chunk size and says why', () => {
        const { fixture, parentForm, host } = render({ chunk_size: 200, chunk_overlap: 0 });

        type(fixture, 'Chunk Overlap', 101);

        expect(parentForm.valid).toBe(false);
        expect(errorTexts(host)).toEqual([`${OVERLAP_ERROR} (100).`]);
    });

    it('accepts an overlap of exactly half of the chunk size', () => {
        const { fixture, parentForm, host } = render({ chunk_size: 200, chunk_overlap: 0 });

        type(fixture, 'Chunk Overlap', 100);

        expect(parentForm.valid).toBe(true);
        expect(errorTexts(host)).toEqual([]);
    });

    it('shows the error on the overlap when the user lowers the chunk size', () => {
        const { fixture, parentForm, host } = render({ chunk_size: 1000, chunk_overlap: 300 });

        type(fixture, 'Chunk Size', 500);

        expect(parentForm.valid).toBe(false);
        expect(errorTexts(host)).toEqual([`${OVERLAP_ERROR} (250).`]);
    });

    it('keeps the limit after the form is rebuilt for another document', () => {
        const { fixture, parentForm } = render({ chunk_size: 1000, chunk_overlap: 300 });
        fixture.componentRef.setInput('params', { chunk_size: 2000, chunk_overlap: 600 });
        fixture.detectChanges();

        type(fixture, 'Chunk Size', 1000);

        expect(parentForm.valid).toBe(false);
    });
});
