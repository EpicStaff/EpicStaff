import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';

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

/** The template reads protected members; the tests reach them the same way. */
interface DialogInternals {
    draft: { set(connection: SurfacePythonTool): void };
    saveAttempted(): boolean;
    save(): void;
    close(): void;
}

function render(readOnly: boolean): { dialog: DialogInternals; close: ReturnType<typeof vi.fn> } {
    const close = vi.fn();
    TestBed.configureTestingModule({
        providers: [
            { provide: DIALOG_DATA, useValue: { tool: TOOL, connection: CONNECTION, readOnly } },
            { provide: DialogRef, useValue: { close } },
        ],
    });
    // The editor has its own spec; only what the dialog closes with is under test.
    TestBed.overrideComponent(ToolConnectionDialogComponent, { set: { template: '', imports: [] } });
    const fixture = TestBed.createComponent(ToolConnectionDialogComponent);
    return { dialog: fixture.componentInstance as unknown as DialogInternals, close };
}

describe('ToolConnectionDialogComponent', () => {
    it('closes with the connection as edited on save', () => {
        const { dialog, close } = render(false);
        const edited = { ...CONNECTION, name: 'orders-eu' };
        dialog.draft.set(edited);

        dialog.save();

        expect(close).toHaveBeenCalledWith(edited);
    });

    it('closes with nothing when cancelled', () => {
        const { dialog, close } = render(false);
        dialog.draft.set({ ...CONNECTION, name: 'orders-eu' });

        dialog.close();

        expect(close).toHaveBeenCalledWith();
    });

    it('does not save a read-only connection', () => {
        const { dialog, close } = render(true);

        dialog.save();

        expect(close).not.toHaveBeenCalled();
    });

    it('stays open and shows the errors when a required setting is empty', () => {
        const { dialog, close } = render(false);
        dialog.draft.set({ ...CONNECTION, settings: {} });

        dialog.save();

        expect(close).not.toHaveBeenCalled();
        expect(dialog.saveAttempted()).toBe(true);
    });

    it('saves once the required setting is filled after a refused save', () => {
        const { dialog, close } = render(false);
        dialog.draft.set({ ...CONNECTION, settings: {} });
        dialog.save();
        const filled = { ...CONNECTION, settings: { db_uri: 'postgres://b' } };
        dialog.draft.set(filled);

        dialog.save();

        expect(close).toHaveBeenCalledWith(filled);
    });
});
