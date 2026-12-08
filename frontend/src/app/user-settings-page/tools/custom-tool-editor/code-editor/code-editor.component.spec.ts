import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import { CodePreferences } from '@shared/models';
import type { editor as MonacoEditor } from 'monaco-editor';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';

import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import { RuffDiagnosticsService } from '../../../../shared/ruff-linter/services/ruff-diagnostics.service';
import { RuffWasmService } from '../../../../shared/ruff-linter/services/ruff-wasm.service';
import { CodeEditorComponent } from './code-editor.component';

describe('CodeEditorComponent', () => {
    let fixture: ComponentFixture<CodeEditorComponent>;
    // The signed-in user, with the code preferences they stored; the rest of their preferences are the defaults.
    const currentUser = signal<{ id: number; preferences: { code: Partial<CodePreferences> } }>({
        id: 1,
        preferences: { code: {} },
    });

    beforeEach(() => {
        currentUser.set({ id: 1, preferences: { code: {} } });
        TestBed.configureTestingModule({
            imports: [CodeEditorComponent],
            providers: [
                { provide: ProfileService, useValue: { currentUserSignal: currentUser } },
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });
        // Monaco does not run in jsdom: render its host element as an unknown custom element instead.
        TestBed.overrideComponent(CodeEditorComponent, {
            remove: { imports: [MonacoEditorModule, FormsModule] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(CodeEditorComponent);
    });

    describe('secret completions', () => {
        interface CompletionSuggestion {
            insertText: string;
        }
        interface CompletionProvider {
            provideCompletionItems(model: unknown, position: unknown): { suggestions: CompletionSuggestion[] };
        }

        class ResizeObserverStub {
            observe(): void {}
            disconnect(): void {}
        }

        let provider: CompletionProvider | null;

        beforeEach(() => {
            provider = null;
            vi.stubGlobal('ResizeObserver', ResizeObserverStub);
            // Monaco itself does not run in jsdom; this stands in for the global the real editor loads.
            vi.stubGlobal('monaco', {
                languages: {
                    CompletionItemKind: { Variable: 4, Constant: 14 },
                    registerCompletionItemProvider: (_language: string, registered: CompletionProvider) => {
                        provider = registered;
                        return { dispose: () => {} };
                    },
                },
            });
        });

        afterEach(() => vi.unstubAllGlobals());

        function suggestionsFor(secretNames: string[]): CompletionSuggestion[] {
            fixture.componentRef.setInput('secretNames', secretNames);
            fixture.detectChanges();
            const position = { lineNumber: 1, column: 7 };
            const model = { getWordUntilPosition: () => ({ startColumn: 7, endColumn: 7 }) };
            const editor = {
                updateOptions: () => {},
                onDidDispose: () => ({ dispose: () => {} }),
                getModel: () => model,
                layout: () => {},
            };
            fixture.componentInstance.onEditorInit(
                editor as unknown as Parameters<CodeEditorComponent['onEditorInit']>[0]
            );
            return provider!.provideCompletionItems(model, position).suggestions;
        }

        // Names stored before the secret-name rule existed: inside an f-string `{…}` runs as code, a quote ends the string.
        it('offers only safe secret names, each as a get_secret call', () => {
            const suggestions = suggestionsFor(['api_key', 'Ключ API-v2.0', "{__import__('os')}", 'x") or y("']);

            expect(suggestions.map((suggestion) => suggestion.insertText)).toEqual([
                'get_secret("api_key")',
                'get_secret("Ключ API-v2.0")',
            ]);
        });
    });

    describe('code editor preferences', () => {
        /** Stands in for the Monaco editor, which does not run in jsdom: keeps every option it was given, as Monaco does. */
        function startEditor(): MonacoEditor.IEditorOptions {
            const options: MonacoEditor.IEditorOptions = {};
            const editor = {
                updateOptions: (next: MonacoEditor.IEditorOptions) => Object.assign(options, next),
                onDidDispose: () => ({ dispose: () => {} }),
                getModel: () => null,
                layout: () => {},
            };
            vi.stubGlobal(
                'ResizeObserver',
                class {
                    observe(): void {}
                    disconnect(): void {}
                }
            );
            fixture.detectChanges();
            fixture.componentInstance.onEditorInit(
                editor as unknown as Parameters<CodeEditorComponent['onEditorInit']>[0]
            );
            return options;
        }

        afterEach(() => vi.unstubAllGlobals());

        it('opens with my font size and word wrap over its own, and goes back to the default size on a reset', () => {
            currentUser.set({ id: 1, preferences: { code: { editor_font_size: 18, editor_word_wrap: false } } });

            const options = startEditor();
            expect(options).toMatchObject({ fontSize: 18, wordWrap: 'off' });

            currentUser.set({ id: 1, preferences: { code: { editor_font_size: null, editor_word_wrap: false } } });
            fixture.detectChanges();

            expect(options).toHaveProperty('fontSize', undefined);
        });
    });
});
