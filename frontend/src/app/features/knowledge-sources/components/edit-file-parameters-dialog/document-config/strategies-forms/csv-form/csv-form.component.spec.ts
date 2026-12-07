import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormGroup } from '@angular/forms';

import { CsvStrategyModel } from '../../../../../models/strategy.model';
import { CsvFormComponent } from './csv-form.component';

function render(params: CsvStrategyModel): { fixture: ComponentFixture<CsvFormComponent>; parentForm: FormGroup } {
    const fixture = TestBed.createComponent(CsvFormComponent);
    const parentForm = new FormGroup({});
    fixture.componentRef.setInput('parentForm', parentForm);
    fixture.componentRef.setInput('params', params);
    fixture.componentRef.setInput('canUpdate', true);
    fixture.detectChanges();
    return { fixture, parentForm };
}

function setField(parentForm: FormGroup, field: string, value: number | null): void {
    parentForm.get(`strategyParams.additionalParams.${field}`)?.setValue(value);
}

describe('CsvFormComponent', () => {
    it.each<[string, CsvStrategyModel, { rows_in_chunk: number; headers_level: number }]>([
        ['the backend defaults when nothing is stored', {}, { rows_in_chunk: 150, headers_level: 1 }],
        [
            'the stored values, a headers level of 0 included',
            { rows_in_chunk: 40, headers_level: 0 },
            { rows_in_chunk: 40, headers_level: 0 },
        ],
    ])('opens with %s', (_, params, expected) => {
        const { parentForm } = render(params);

        expect(parentForm.get('strategyParams.additionalParams')?.value).toEqual(expected);
        expect(parentForm.valid).toBe(true);
    });

    it.each<[string, number, boolean]>([
        ['rows_in_chunk', 0, false],
        ['rows_in_chunk', -5, false],
        ['rows_in_chunk', 1, true],
        ['rows_in_chunk', 10000, true],
        ['rows_in_chunk', 10001, false],
        ['rows_in_chunk', 2.5, false],
        ['headers_level', -1, false],
        ['headers_level', 0, true],
        ['headers_level', 100, true],
        ['headers_level', 101, false],
        ['headers_level', 1.5, false],
    ])('validates %s = %s against the backend limits (valid: %s)', (field, value, valid) => {
        const { parentForm } = render({});

        setField(parentForm, field, value);

        expect(parentForm.valid).toBe(valid);
    });
});
