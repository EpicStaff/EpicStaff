import { Component, forwardRef, input } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ControlValueAccessor, FormControl, NG_VALUE_ACCESSOR, ReactiveFormsModule } from '@angular/forms';
import { AppSvgIconComponent } from '@shared/components';
import { JsonSchemaProperty } from '@shared/models';

import { SurfacePythonTool } from '../../../../../../../models/surface.model';
import { SurfaceToolOption } from '../../../../../../../models/surface-card.model';
import { ToolConnectionEditorComponent } from './tool-connection-editor.component';

const TOOL: SurfaceToolOption = {
    id: 4,
    name: 'Database Search',
    description: 'Search a database.',
    kind: 'python',
    settingVariables: [{ name: 'db_uri', type: 'string', description: '', inputType: 'user_input', mustBeSet: true }],
};

/** Stands in for the shared text input: a plain input labelled as the field. */
@Component({
    selector: 'app-custom-input',
    template: '<input [attr.aria-label]="label()" (input)="onInput($event)" />',
    providers: [{ provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => CustomInputStubComponent), multi: true }],
})
class CustomInputStubComponent implements ControlValueAccessor {
    readonly label = input('');
    readonly tooltipText = input('');
    readonly placeholder = input('');

    private onChange: (value: string) => void = () => undefined;

    writeValue(): void {}

    registerOnChange(onChange: (value: string) => void): void {
        this.onChange = onChange;
    }

    registerOnTouched(): void {}

    protected onInput(event: Event): void {
        this.onChange((event.target as HTMLInputElement).value);
    }
}

/** Stands in for the shared schema field: an input named after the setting, showing its widget and its error. */
@Component({
    selector: 'app-schema-field',
    imports: [ReactiveFormsModule],
    template: `
        <input
            [attr.aria-label]="property().title"
            [formControl]="control()"
        />
        <span class="schema-field-stub__error">{{ error() }}</span>
    `,
})
class SchemaFieldStubComponent {
    readonly property = input.required<JsonSchemaProperty>();
    readonly control = input.required<FormControl<unknown>>();
    readonly required = input(false);
    readonly error = input('');
}

function render(
    connection: SurfacePythonTool,
    readOnly = false
): { fixture: ComponentFixture<ToolConnectionEditorComponent>; emitted: SurfacePythonTool[] } {
    TestBed.overrideComponent(ToolConnectionEditorComponent, {
        set: {
            imports: [AppSvgIconComponent, ReactiveFormsModule, CustomInputStubComponent, SchemaFieldStubComponent],
        },
    });
    const fixture = TestBed.createComponent(ToolConnectionEditorComponent);
    fixture.componentRef.setInput('tool', TOOL);
    fixture.componentRef.setInput('connection', connection);
    fixture.componentRef.setInput('readOnly', readOnly);
    fixture.detectChanges();
    const emitted: SurfacePythonTool[] = [];
    fixture.componentInstance.connectionChange.subscribe((changed) => emitted.push(changed));
    return { fixture, emitted };
}

function host(fixture: ComponentFixture<ToolConnectionEditorComponent>): HTMLElement {
    return fixture.nativeElement as HTMLElement;
}

function settingInput(fixture: ComponentFixture<ToolConnectionEditorComponent>): HTMLInputElement {
    return host(fixture).querySelector<HTMLInputElement>('input[aria-label="db_uri"]')!;
}

function type(fixture: ComponentFixture<ToolConnectionEditorComponent>, field: HTMLInputElement, text: string): void {
    field.value = text;
    field.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

describe('ToolConnectionEditorComponent edits', () => {
    it('emits the whole connection, its name trimmed and an emptied setting left out so the tool default applies', () => {
        const { fixture, emitted } = render({
            id: 9,
            python_tool: 4,
            mode: 'allow',
            name: 'Orders',
            description: '',
            settings: { db_uri: 'postgres://a' },
        });

        type(fixture, host(fixture).querySelector<HTMLInputElement>('input[aria-label="Name"]')!, '  Orders DB  ');
        type(fixture, settingInput(fixture), '');

        expect(emitted.at(-1)).toEqual({
            id: 9,
            python_tool: 4,
            mode: 'allow',
            name: 'Orders DB',
            description: '',
            settings: {},
        });
    });

    it('offers no secret switch and emits nothing while read-only', () => {
        const { fixture, emitted } = render({ python_tool: 4, mode: 'allow', settings: {} }, true);

        type(fixture, host(fixture).querySelector<HTMLInputElement>('input[aria-label="Name"]')!, 'Renamed');

        expect(host(fixture).querySelector('.connection__secret-toggle')).toBeNull();
        expect(emitted).toEqual([]);
    });
});
