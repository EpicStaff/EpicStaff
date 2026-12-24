import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, input, output } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { AuthorshipDetailsSource, JsonEditorComponent } from '@shared/components';
import { Subject } from 'rxjs';

import { PLATFORM_IS_MAC } from '../../../core/services/platform-is-mac.token';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { FLOW_EDITOR_PREVIEW } from '../../core/providers/flow-editor-preview.token';
import { renderCodeDiffViewWithStubEditor } from '../code-diff-view/code-diff-view.testing';
import { DomainDialogComponent } from './domain-dialog.component';

// The real editor is Monaco, which jsdom cannot run; the test hands the dialog a stand-in editor through it.
@Component({ selector: 'app-json-editor', template: '' })
class JsonEditorStubComponent {
    readonly jsonData = input('');
    readonly readonly = input(false);
    readonly fullHeight = input(false);
    readonly jsonChange = output<string>();
    readonly validationChange = output<boolean>();
    readonly editorReady = output<unknown>();
}

const AUTHORSHIP: AuthorshipDetailsSource = {
    created_by: null,
    created_at: null,
    last_edited_by: null,
    last_edited_at: null,
};

/** Opens the dialog on these variables; `openEditor` hands it the stand-in editor, as Monaco does once it has loaded. */
function openDialog(initialData: Record<string, unknown>) {
    TestBed.configureTestingModule({
        providers: [
            { provide: DIALOG_DATA, useValue: { initialData, authorship: AUTHORSHIP, variablesDiff: null } },
            {
                provide: DialogRef,
                useValue: {
                    close: () => undefined,
                    backdropClick: new Subject<MouseEvent>(),
                    keydownEvents: new Subject<KeyboardEvent>(),
                },
            },
            { provide: FLOW_EDITOR_PREVIEW, useValue: false },
            { provide: PLATFORM_IS_MAC, useValue: false },
            { provide: PermissionsService, useValue: { can: () => true } },
        ],
    });
    TestBed.overrideComponent(DomainDialogComponent, {
        remove: { imports: [JsonEditorComponent] },
        add: { imports: [JsonEditorStubComponent] },
    });
    renderCodeDiffViewWithStubEditor();
    const fixture = TestBed.createComponent(DomainDialogComponent);
    fixture.detectChanges();
    const jsonEditor: JsonEditorStubComponent = fixture.debugElement.query(
        By.directive(JsonEditorStubComponent)
    ).componentInstance;
    return {
        fixture,
        shownJson: jsonEditor.jsonData(),
        openEditor: (editor: unknown) => jsonEditor.editorReady.emit(editor),
    };
}

// Monaco's own key codes.
const MONACO_KEYS = { KeyMod: { CtrlCmd: 2048, WinCtrl: 256 }, KeyCode: { Space: 10, KeyI: 39 } };

describe('DomainDialogComponent variable picker keys', () => {
    afterEach(() => vi.unstubAllGlobals());

    // Monaco's `addCommand` binds for the whole page and is never removed, which broke the suggestion keys in every
    // other code editor once this dialog had been open. The stand-in editor offers only `addAction`.
    it('gives the keys back to other code editors when the dialog closes', () => {
        vi.stubGlobal('monaco', MONACO_KEYS);
        const { fixture, openEditor } = openDialog({});
        const bindings = new Set<number>();
        openEditor({
            addAction: (action: { keybindings?: number[] }) => {
                const keys = action.keybindings ?? [];
                keys.forEach((keybinding) => bindings.add(keybinding));
                return { dispose: () => keys.forEach((keybinding) => bindings.delete(keybinding)) };
            },
            onKeyDown: () => ({ dispose: () => undefined }),
            onDidChangeCursorPosition: () => ({ dispose: () => undefined }),
        });
        expect(bindings.size).toBeGreaterThan(0);

        fixture.destroy();

        expect([...bindings]).toEqual([]);
    });
});

describe('DomainDialogComponent picking a variable', () => {
    afterEach(() => vi.unstubAllGlobals());

    const VARIABLES = {
        variables: { context: { items: ['a', 'b'], counter: 3, customer: { name: 'Ann', tier: 'gold' } } },
        persistent_variables: {
            user: ['context.counter', 'context.customer.name'],
            organization: ['context.customer.tier'],
        },
    };

    /**
     * Puts the cursor at `|` of `cursorAt`, opens the picker, clicks `items` and returns the JSON left in the editor.
     * The stand-in editor counts the whole text as one line, so a column is an offset + 1.
     */
    function pickItemsAt(cursorAt: string): string {
        class Range {
            constructor(
                readonly startLineNumber: number,
                readonly startColumn: number,
                readonly endLineNumber: number,
                readonly endColumn: number
            ) {}
        }
        vi.stubGlobal('monaco', { ...MONACO_KEYS, Range });
        const { shownJson, openEditor } = openDialog(VARIABLES);
        let text = shownJson;
        const cursor = text.indexOf(cursorAt.replace('|', '')) + cursorAt.indexOf('|');
        const model = {
            getValue: () => text,
            getOffsetAt: (position: { column: number }) => position.column - 1,
            getPositionAt: (offset: number) => ({ lineNumber: 1, column: offset + 1 }),
        };
        let pressSuggestionKey: () => void = () => undefined;
        openEditor({
            addAction: (action: { run: () => void }) => {
                pressSuggestionKey = action.run;
                return { dispose: () => undefined };
            },
            onKeyDown: () => ({ dispose: () => undefined }),
            onDidChangeCursorPosition: () => ({ dispose: () => undefined }),
            getModel: () => model,
            getPosition: () => model.getPositionAt(cursor),
            getScrolledVisiblePosition: () => ({ left: 0, top: 0, height: 0 }),
            getDomNode: () => document.body,
            focus: () => undefined,
            executeEdits: (_source: string, edits: { range: Range; text: string }[]) => {
                for (const edit of edits) {
                    text = text.slice(0, edit.range.startColumn - 1) + edit.text + text.slice(edit.range.endColumn - 1);
                }
            },
        });

        pressSuggestionKey();
        const option = Array.from(document.querySelectorAll('app-autocomplete-overlay li')).find(
            (item) => item.querySelector('.item-key')?.textContent === 'items'
        );
        option!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
        return text;
    }

    it('adds the variable and keeps the value when the cursor is right after its closing quote', () => {
        const json = pickItemsAt('"context.customer.name"|');

        expect(JSON.parse(json).persistent_variables).toEqual({
            user: ['context.counter', 'context.customer.name', 'context.items'],
            organization: ['context.customer.tier'],
        });
    });

    it('replaces the value when the cursor is between its quotes', () => {
        const json = pickItemsAt('"context.customer|.name"');

        expect(JSON.parse(json).persistent_variables).toEqual({
            user: ['context.counter', 'context.items'],
            organization: ['context.customer.tier'],
        });
    });
});
