import { TestBed } from '@angular/core/testing';

import { createShortcutsFixture } from '../../../../../../visual-programming/components/shortcuts-editor/testing/shortcuts-editor.fixture';
import { KeymapService } from '../../../../../../visual-programming/services/keymap.service';
import { ShortcutsModalComponent } from './shortcuts-modal.component';

/** The popover around the shortcuts editor; the list and its editing are covered by the editor's own spec. */
describe('ShortcutsModalComponent', () => {
    const { setUp, tearDown, create, loadUser, render, nextPatch, buttonNamed, click, press } =
        createShortcutsFixture(ShortcutsModalComponent);

    afterEach(() => tearDown());

    it('keeps keys pressed in the popover from reaching the canvas', () => {
        setUp();
        const undo = vi.fn();
        const deleteNodes = vi.fn();
        const keymap = TestBed.inject(KeymapService);
        keymap.register('editing.undo', undo);
        keymap.register('editing.delete', deleteNodes);
        loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
        create({ open: true, pos: { top: 10, left: 10 } });
        render();
        click(buttonNamed('Delete Agent Node shortcut'));
        nextPatch().succeed();
        const insidePopover = buttonNamed('Add shortcut');

        press(insidePopover, { key: 'z', code: 'KeyZ', ctrlKey: true });
        press(insidePopover, { key: 'Delete', code: 'Delete' });

        expect(undo).not.toHaveBeenCalled();
        expect(deleteNodes).not.toHaveBeenCalled();
    });
});
