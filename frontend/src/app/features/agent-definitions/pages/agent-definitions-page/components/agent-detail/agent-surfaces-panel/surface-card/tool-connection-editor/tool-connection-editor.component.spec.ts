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
    nameControl: { setValue(value: string): void };
    secretSettings(): ReadonlySet<string>;
    missingSettings(): ReadonlySet<string>;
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

describe('ToolConnectionEditorComponent edits', () => {
    it('emits the whole connection when one field changes', () => {
        const fixture = render({
            id: 9,
            python_tool: 4,
            mode: 'allow',
            name: 'Orders',
            description: '',
            settings: { db_uri: 'postgres://a' },
        });
        const emitted: SurfacePythonTool[] = [];
        fixture.componentInstance.connectionChange.subscribe((connection) => emitted.push(connection));

        internals(fixture).nameControl.setValue('  Orders DB  ');

        expect(emitted.at(-1)).toEqual({
            id: 9,
            python_tool: 4,
            mode: 'allow',
            name: 'Orders DB',
            description: '',
            settings: { db_uri: 'postgres://a' },
        });
    });

    it('leaves out a setting emptied so the tool default applies', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: { db_uri: 'postgres://a' } });
        const emitted: SurfacePythonTool[] = [];
        fixture.componentInstance.connectionChange.subscribe((connection) => emitted.push(connection));

        internals(fixture).settingRows()[0].control.setValue('');

        expect(emitted.at(-1)?.settings).toEqual({});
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

    it('emits nothing while read-only', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: {} });
        fixture.componentRef.setInput('readOnly', true);
        fixture.detectChanges();
        const emitted: SurfacePythonTool[] = [];
        fixture.componentInstance.connectionChange.subscribe((connection) => emitted.push(connection));

        internals(fixture).nameControl.setValue('Renamed');

        expect(emitted).toEqual([]);
    });
});

describe('ToolConnectionEditorComponent required settings', () => {
    it('marks nothing before the user tries to save', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: {} });

        expect(internals(fixture).missingSettings().size).toBe(0);
    });

    it('marks an empty required setting once errors are shown, and clears it when filled', () => {
        const fixture = render({ python_tool: 4, mode: 'allow', settings: {} });
        fixture.componentRef.setInput('showErrors', true);
        fixture.detectChanges();

        expect(internals(fixture).missingSettings().has('db_uri')).toBe(true);

        internals(fixture).settingRows()[0].control.setValue('postgres://a');

        expect(internals(fixture).missingSettings().has('db_uri')).toBe(false);
    });
});
