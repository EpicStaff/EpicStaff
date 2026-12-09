import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormGroup } from '@angular/forms';

import { TokenStrategyModel } from '../../../../../models/strategy.model';
import { TokenFormComponent } from './token-form.component';

function render(params: TokenStrategyModel): {
    fixture: ComponentFixture<TokenFormComponent>;
    parentForm: FormGroup;
} {
    const fixture = TestBed.createComponent(TokenFormComponent);
    const parentForm = new FormGroup({});
    fixture.componentRef.setInput('parentForm', parentForm);
    fixture.componentRef.setInput('params', params);
    fixture.detectChanges();
    return { fixture, parentForm };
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

describe('TokenFormComponent chunk overlap limit', () => {
    it('rejects an overlap above half of the chunk size, also after the form is rebuilt for another document', () => {
        const { fixture, parentForm } = render({ chunk_size: 1000, chunk_overlap: 300 });
        fixture.componentRef.setInput('params', { chunk_size: 2000, chunk_overlap: 600 });
        fixture.detectChanges();

        type(fixture, 'Chunk Size', 1000);

        expect(parentForm.valid).toBe(false);
    });
});
