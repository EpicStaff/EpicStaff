import { Component, Provider } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { FieldChange, NodeDiffStatus } from '../../utils/diff';
import { provideChangesTabDiff } from '../missing-reference-note/missing-reference-note.testing';
import { DiffFieldMarkComponent } from './diff-field-mark.component';

/** Panel fields wrapped in the mark: one the diff changes, one it does not. */
@Component({
    imports: [DiffFieldMarkComponent],
    template: `
        <app-diff-field-mark
            id="output-path"
            [diffField]="'output_variable_path'"
        >
            <label>Output Variable Path</label>
            <span>variables.name</span>
        </app-diff-field-mark>
        <app-diff-field-mark
            id="venv"
            [diffField]="'python_code.venv_id'"
        >
            <label>Venv</label>
        </app-diff-field-mark>
    `,
})
class PanelFieldsComponent {}

const OUTPUT_PATH_CHANGE: FieldChange = {
    path: 'output_variable_path',
    field: 'output_variable_path',
    status: 'changed',
    current: 'variables.previous_name',
    version: 'variables.name',
};

const onDiff = (status: NodeDiffStatus, fields: FieldChange[] = [OUTPUT_PATH_CHANGE]): Provider =>
    provideChangesTabDiff({ status, fields });

let fixture: ComponentFixture<PanelFieldsComponent>;

function render(providers: Provider[]): void {
    TestBed.configureTestingModule({ providers });
    fixture = TestBed.createComponent(PanelFieldsComponent);
    fixture.detectChanges();
}

const element = (id: string): HTMLElement => fixture.nativeElement.querySelector(`#${id}`);
const isMarked = (id: string): boolean => element(id).classList.contains('diff-field-mark--shown');
const tooltip = (): HTMLElement | null => document.querySelector('.diff-field-mark__tooltip');
/** The tooltip's current value, struck parts in brackets. */
const tooltipValue = (): string =>
    Array.from(tooltip()!.querySelectorAll<HTMLElement>('.diff-field-mark__tooltip-value > span'))
        .map((part) =>
            part.classList.contains('diff-field-mark__struck') ? `[${part.textContent}]` : part.textContent
        )
        .join('');

function hover(id: string): void {
    element(id).dispatchEvent(new Event('mouseenter'));
    fixture.detectChanges();
}

describe('DiffFieldMarkComponent', () => {
    it('marks only the field a restore changes, showing its current value with the part a restore replaces struck', () => {
        render([onDiff('changed')]);

        expect(isMarked('output-path')).toBe(true);
        expect(isMarked('venv')).toBe(false);

        hover('venv');
        expect(tooltip()).toBeNull();

        hover('output-path');
        expect(tooltipValue()).toBe('variables.[previous_]name');
    });

    it.each([
        { case: 'the node is added', providers: () => [onDiff('added')] },
        { case: 'the node is removed', providers: () => [onDiff('deleted')] },
        { case: 'off the Changes tab (Preview tab, live editor)', providers: () => [] },
    ])('marks nothing when $case', ({ providers }) => {
        render(providers());

        expect(isMarked('output-path')).toBe(false);
        hover('output-path');
        expect(tooltip()).toBeNull();
    });
});
