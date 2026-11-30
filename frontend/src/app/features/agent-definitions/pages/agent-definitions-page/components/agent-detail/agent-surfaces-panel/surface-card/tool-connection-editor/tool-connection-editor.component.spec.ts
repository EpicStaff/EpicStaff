import { ComponentFixture, TestBed } from '@angular/core/testing';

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

/** The template reads protected members; the tests reach them the same way. */
interface EditorInternals {
    secretSettings(): ReadonlySet<string>;
    toggleSecret(name: string): void;
    settingRows(): { variable: { name: string }; control: { value: unknown; setValue(value: unknown): void } }[];
}

function render(connection: SurfacePythonTool): ComponentFixture<ToolConnectionEditorComponent> {
    // The fields themselves are shared controls with their own specs; only the editor's logic is under test.
    TestBed.overrideComponent(ToolConnectionEditorComponent, { set: { template: '', imports: [] } });
    const fixture = TestBed.createComponent(ToolConnectionEditorComponent);
    fixture.componentRef.setInput('tool', TOOL);
    fixture.componentRef.setInput('connection', connection);
    fixture.detectChanges();
    return fixture;
}

function internals(fixture: ComponentFixture<ToolConnectionEditorComponent>): EditorInternals {
    return fixture.componentInstance as unknown as EditorInternals;
}

describe('ToolConnectionEditorComponent secret settings', () => {
    it('edits a setting holding a secret reference with the secret picker', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: { db_uri: 'epicstaff_secret(prod_db)' } });

        expect(internals(fixture).secretSettings().has('db_uri')).toBe(true);
    });

    it('keeps the secret picker once the emptied setting comes back from the surface', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: {} });
        internals(fixture).toggleSecret('db_uri');

        // Switching empties the setting; the surface sends the connection back without it.
        fixture.componentRef.setInput('connection', { python_tool: 4, mode: 'allow', settings: {} });
        fixture.detectChanges();

        expect(internals(fixture).secretSettings().has('db_uri')).toBe(true);
    });

    it('goes back to a typed value when the setting comes back holding one', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: {} });
        internals(fixture).toggleSecret('db_uri');

        fixture.componentRef.setInput('connection', {
            python_tool: 4,
            mode: 'allow',
            settings: { db_uri: 'postgres://typed' },
        });
        fixture.detectChanges();

        expect(internals(fixture).secretSettings().has('db_uri')).toBe(false);
    });
});

describe('ToolConnectionEditorComponent typing while a save comes back', () => {
    it('keeps what was typed after the last edit went out when the server echoes that edit', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: { db_uri: 'postgres://a' } });
        const control = internals(fixture).settingRows()[0].control;
        control.setValue('postgres://ab');

        // The surface comes back from the server holding the older value, as a new object.
        fixture.componentRef.setInput('connection', {
            id: 9,
            python_tool: 4,
            mode: 'allow',
            settings: { db_uri: 'postgres://a' },
        });
        fixture.detectChanges();

        expect(control.value).toBe('postgres://ab');
    });

    it('shows a value someone else changed', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: { db_uri: 'postgres://a' } });

        fixture.componentRef.setInput('connection', {
            python_tool: 4,
            mode: 'allow',
            settings: { db_uri: 'postgres://other' },
        });
        fixture.detectChanges();

        expect(internals(fixture).settingRows()[0].control.value).toBe('postgres://other');
    });
});
