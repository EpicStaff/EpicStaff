import { CdtTreeKeyState, resolveTreeKeyAction } from './cdt-decision-tree-keyboard.util';

type KeyEvent = Parameters<typeof resolveTreeKeyAction>[0];

const IDLE: CdtTreeKeyState = {
    detailOpen: false,
    explainMenuOpen: false,
    searchOpen: false,
    searchExpanded: false,
    searchHasText: false,
    targetIsSearch: false,
};

function key(value: string, code: string, ctrlKey = false, metaKey = false): KeyEvent {
    return { key: value, code, ctrlKey, metaKey };
}

describe('resolveTreeKeyAction', () => {
    // The flow page behind the dialog would act on these: delete the selected node, save, undo, paste.
    it.each([
        ['Delete', key('Delete', 'Delete'), false],
        ['Backspace', key('Backspace', 'Backspace'), false],
        ['Ctrl+S', key('s', 'KeyS', true), true],
        ['Cmd+S', key('s', 'KeyS', false, true), true],
        ['Ctrl+S on a RU layout', key('ы', 'KeyS', true), true],
        ['Ctrl+S on Dvorak', key('s', 'Semicolon', true), true],
        ['Ctrl+Z', key('z', 'KeyZ', true), false],
        ['Cmd+Z', key('z', 'KeyZ', false, true), false],
        ['Ctrl+Z on a German layout', key('z', 'KeyY', true), false],
        ['Ctrl+Y', key('y', 'KeyY', true), false],
        ['Ctrl+V', key('v', 'KeyV', true), false],
    ])('keeps %s from reaching the flow page', (_label, event, preventDefault) => {
        expect(resolveTreeKeyAction(event, IDLE)).toEqual({ action: 'none', stopPropagation: true, preventDefault });
    });

    it('keeps Ctrl+S from the page even while typing in the search box', () => {
        expect(resolveTreeKeyAction(key('s', 'KeyS', true), { ...IDLE, targetIsSearch: true })).toEqual({
            action: 'none',
            stopPropagation: true,
            preventDefault: true,
        });
    });
});
