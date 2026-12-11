import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import type { editor as MonacoEditor } from 'monaco-editor';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';

import { ToastService } from '../../../services/notifications';
import { JsonEditorComponent } from './json-editor.component';

describe('JsonEditorComponent', () => {
    let fixture: ComponentFixture<JsonEditorComponent>;

    beforeEach(() => {
        TestBed.configureTestingModule({
            imports: [JsonEditorComponent],
            providers: [{ provide: ToastService, useValue: { success: vi.fn() } }],
        });
        // Monaco does not run in jsdom: render its host element as an unknown custom element instead.
        TestBed.overrideComponent(JsonEditorComponent, {
            remove: { imports: [MonacoEditorModule, FormsModule] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(JsonEditorComponent);
    });

    it('treats empty content as valid only when empty is allowed', () => {
        const validity: boolean[] = [];
        fixture.componentInstance.validationChange.subscribe((valid) => validity.push(valid));

        fixture.componentInstance.onJsonChange('');
        fixture.componentRef.setInput('allowEmpty', true);
        fixture.componentInstance.onJsonChange('  ');

        expect(validity).toEqual([false, true]);
    });

    describe('while the format it starts on load is still running', () => {
        // Loads `value` into a stand-in for Monaco whose format-document action never settles (the first format
        // waits for Monaco's JSON worker) and returns what the editor emits through jsonChange from then on.
        function loadWithPendingFormat(value: string): string[] {
            const editor = {
                updateOptions: () => undefined,
                setValue: () => undefined,
                getAction: () => ({ run: () => new Promise<void>(() => undefined) }),
            } as unknown as MonacoEditor.IStandaloneCodeEditor;
            fixture.componentRef.setInput('jsonData', value);
            fixture.componentInstance.onEditorInit(editor);

            const emitted: string[] = [];
            fixture.componentInstance.jsonChange.subscribe((json) => emitted.push(json));
            return emitted;
        }

        it.each([
            ['a changed value', '{"a":1}', '{"a":2}'],
            ['whitespace changed inside a string', '{"note":"a b"}', '{"note":"a  b"}'],
        ])('emits a user edit at once: %s', (_case, loaded, edited) => {
            const emitted = loadWithPendingFormat(loaded);

            // The template routes every editor content change through (ngModelChange) to onJsonChange.
            fixture.componentInstance.onJsonChange(edited);

            expect(emitted).toEqual([edited]);
        });

        it.each([
            ['the echo of the loaded value', '{"a":1}'],
            ['the formatter re-indenting it', '{\n  "a": 1\n}'],
        ])('does not emit a change that only re-spaces the loaded value: %s', (_case, change) => {
            const emitted = loadWithPendingFormat('{"a":1}');

            fixture.componentInstance.onJsonChange(change);

            expect(emitted).toEqual([]);
        });
    });
});
