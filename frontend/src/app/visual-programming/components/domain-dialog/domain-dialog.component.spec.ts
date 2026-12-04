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

describe('DomainDialogComponent variable picker keys', () => {
    afterEach(() => vi.unstubAllGlobals());

    // Monaco's `addCommand` binds for the whole page and is never removed, which broke the suggestion keys in every
    // other code editor once this dialog had been open. The stand-in editor offers only `addAction`.
    it('gives the keys back to other code editors when the dialog closes', () => {
        TestBed.configureTestingModule({
            providers: [
                { provide: DIALOG_DATA, useValue: { initialData: {}, authorship: AUTHORSHIP, variablesDiff: null } },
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
        // Monaco's own key codes.
        vi.stubGlobal('monaco', { KeyMod: { CtrlCmd: 2048, WinCtrl: 256 }, KeyCode: { Space: 10, KeyI: 39 } });
        const bindings = new Set<number>();
        const editor = {
            addAction: (action: { keybindings?: number[] }) => {
                const keys = action.keybindings ?? [];
                keys.forEach((keybinding) => bindings.add(keybinding));
                return { dispose: () => keys.forEach((keybinding) => bindings.delete(keybinding)) };
            },
            onKeyDown: () => ({ dispose: () => undefined }),
            onDidChangeCursorPosition: () => ({ dispose: () => undefined }),
        };
        fixture.debugElement.query(By.directive(JsonEditorStubComponent)).componentInstance.editorReady.emit(editor);
        expect(bindings.size).toBeGreaterThan(0);

        fixture.destroy();

        expect([...bindings]).toEqual([]);
    });
});
