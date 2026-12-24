import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, CUSTOM_ELEMENTS_SCHEMA, input, output } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { EnterSubmitDirective } from '@shared/directives';
import { EMPTY } from 'rxjs';

import { createFakeDialogRef } from '../../../../../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { SurfacePythonTool } from '../../../../../../../models/surface.model';
import { SurfaceToolOption } from '../../../../../../../models/surface-card.model';
import { ToolConnectionDialogComponent } from './tool-connection-dialog.component';

const TOOL: SurfaceToolOption = {
    id: 4,
    name: 'Database Search',
    description: '',
    kind: 'python',
    settingVariables: [{ name: 'db_uri', type: 'string', description: '', inputType: 'user_input', mustBeSet: true }],
};
const CONNECTION: SurfacePythonTool = {
    id: 9,
    python_tool: 4,
    mode: 'allow',
    name: 'orders',
    settings: { db_uri: 'postgres://a' },
};

/** Stands in for the connection editor, which has its own spec: the dialog only hears its edits. */
@Component({ selector: 'app-tool-connection-editor', template: '' })
class ToolConnectionEditorStubComponent {
    readonly tool = input.required<SurfaceToolOption>();
    readonly connection = input.required<SurfacePythonTool>();
    readonly readOnly = input(false);
    readonly showErrors = input(false);
    readonly connectionChange = output<SurfacePythonTool>();
}

function render(readOnly: boolean): {
    fixture: ComponentFixture<ToolConnectionDialogComponent>;
    close: ReturnType<typeof vi.fn>;
} {
    const close = vi.fn();
    TestBed.configureTestingModule({
        providers: [
            { provide: DIALOG_DATA, useValue: { tool: TOOL, connection: CONNECTION, readOnly } },
            { provide: DialogRef, useValue: { ...createFakeDialogRef(), close, keydownEvents: EMPTY } },
        ],
    });
    // The shell, the footer buttons and icons stay plain custom elements: a click on one still reaches the dialog.
    TestBed.overrideComponent(ToolConnectionDialogComponent, {
        set: { imports: [EnterSubmitDirective, ToolConnectionEditorStubComponent], schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(ToolConnectionDialogComponent);
    fixture.detectChanges();
    return { fixture, close };
}

function editor(fixture: ComponentFixture<ToolConnectionDialogComponent>): ToolConnectionEditorStubComponent {
    return fixture.debugElement.query(By.directive(ToolConnectionEditorStubComponent)).componentInstance;
}

function edit(fixture: ComponentFixture<ToolConnectionDialogComponent>, connection: SurfacePythonTool): void {
    editor(fixture).connectionChange.emit(connection);
    fixture.detectChanges();
}

function footerButtons(fixture: ComponentFixture<ToolConnectionDialogComponent>): HTMLElement[] {
    return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('app-button[dialogFooter]'));
}

function click(fixture: ComponentFixture<ToolConnectionDialogComponent>, label: string): void {
    footerButtons(fixture)
        .find((button) => button.textContent?.trim() === label)!
        .click();
    fixture.detectChanges();
}

describe('ToolConnectionDialogComponent', () => {
    it('closes with the connection as edited on Save', () => {
        const { fixture, close } = render(false);
        const edited = { ...CONNECTION, name: 'orders-eu' };
        edit(fixture, edited);

        click(fixture, 'Save');

        expect(close).toHaveBeenCalledExactlyOnceWith(edited);
    });

    it('closes with nothing on Cancel, dropping the edit', () => {
        const { fixture, close } = render(false);
        edit(fixture, { ...CONNECTION, name: 'orders-eu' });

        click(fixture, 'Cancel');

        expect(close).toHaveBeenCalledExactlyOnceWith();
    });

    it('offers only Close for a read-only connection', () => {
        const { fixture } = render(true);

        expect(footerButtons(fixture).map((button) => button.textContent?.trim())).toEqual(['Close']);
    });

    it('stays open marking the empty required setting on Save, and saves once it is filled', () => {
        const { fixture, close } = render(false);
        edit(fixture, { ...CONNECTION, settings: {} });

        click(fixture, 'Save');

        expect(close).not.toHaveBeenCalled();
        expect(editor(fixture).showErrors()).toBe(true);

        const filled = { ...CONNECTION, settings: { db_uri: 'postgres://b' } };
        edit(fixture, filled);
        click(fixture, 'Save');

        expect(close).toHaveBeenCalledExactlyOnceWith(filled);
    });
});
