import { TestBed } from '@angular/core/testing';
import { of, Subject } from 'rxjs';

import { FAKE_MONACO, useFakeJsonEditor } from '../../testing/fake-json-editor.component';
import { EntryCellEditorComponent, EntryCellEditorParams } from './entry-cell-editor.component';

// AG Grid renders the editor, then attaches it (focus) and lets Monaco come up after a render.
async function attach(fixture: { detectChanges: () => void; whenStable: () => Promise<unknown> }): Promise<void> {
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
}

function renderEditor(params: Partial<EntryCellEditorParams>) {
    const stopEditing = vi.fn();
    // The cell's key handling (Tab, Esc), which the popup hands keys to.
    const onKeyDown = vi.fn<(event: KeyboardEvent) => void>();
    const fixture = TestBed.createComponent(EntryCellEditorComponent);
    const element = fixture.nativeElement as HTMLElement;
    // In the document, as the grid's popup is, so focus can land in it.
    document.body.appendChild(element);
    fixture.componentInstance.agInit({
        multiline: true,
        ariaLabel: 'Value (JSON)',
        placeholder: '',
        error: null,
        text$: of('null'),
        committed: vi.fn(),
        stopEditing,
        onKeyDown,
        ...params,
    } as EntryCellEditorParams);
    fixture.detectChanges();
    const field = () => element.querySelector<HTMLTextAreaElement>('app-json-editor textarea');
    return { fixture, field, stopEditing, onKeyDown };
}

function press(target: Element | null, init: KeyboardEventInit): void {
    target?.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
}

describe('EntryCellEditorComponent value JSON editor', () => {
    beforeEach(() => {
        vi.stubGlobal('monaco', FAKE_MONACO);
        useFakeJsonEditor();
    });
    afterEach(() => {
        vi.unstubAllGlobals();
        document.body.innerHTML = '';
    });

    it('returns what the editor holds, also edits it never reported (made while it formatted its value)', async () => {
        const { fixture, field } = renderEditor({});
        await attach(fixture);
        const textarea = field();
        if (!textarea) throw new Error('no editor');
        // No input event: the JSON editor ignores changes while it formats the value it opened with.
        textarea.value = '{"c": 3}';
        expect(fixture.componentInstance.getValue()).toBe('{"c": 3}');
    });

    it("shows a rejected empty value as empty, not as the JSON editor's {}, so it is what a commit saves", async () => {
        const { fixture, field } = renderEditor({ text$: of('') });
        await attach(fixture);
        expect(field()?.value).toBe('');
        expect(fixture.componentInstance.getValue()).toBe('');
    });

    it('binds its keys for its own editor only, leaving another Monaco editor alone', async () => {
        const first = renderEditor({});
        const second = renderEditor({});
        await attach(first.fixture);
        await attach(second.fixture);

        // In the first: page-wide bindings would run the newer, second editor's.
        press(first.field(), { key: 'Tab' });
        press(first.field(), { key: 'Enter', ctrlKey: true });
        expect(first.onKeyDown).toHaveBeenCalledTimes(1);
        expect(first.stopEditing).toHaveBeenCalledTimes(1);
        expect(second.onKeyDown).not.toHaveBeenCalled();
        expect(second.stopEditing).not.toHaveBeenCalled();
    });

    it('cancels a commit made before the text has loaded, and saves normally once it has', async () => {
        const text$ = new Subject<string>();
        const { fixture, field } = renderEditor({ text$ });
        fixture.componentInstance.afterGuiAttached();
        expect(field()).toBeNull();
        expect(fixture.componentInstance.isCancelAfterEnd()).toBe(true);

        text$.next('{"a": 1}');
        await attach(fixture);
        expect(fixture.componentInstance.isCancelAfterEnd()).toBe(false);
        expect(fixture.componentInstance.getValue()).toBe('{"a": 1}');
    });
});
