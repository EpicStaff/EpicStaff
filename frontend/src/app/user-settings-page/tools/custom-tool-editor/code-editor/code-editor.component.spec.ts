import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { CodeDefaults } from '@shared/models';
import type { editor as MonacoEditor } from 'monaco-editor';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';

import { ProfileService } from '../../../../services/auth/profile.service';
import { RuffDiagnosticsService } from '../../../../shared/ruff-linter/services/ruff-diagnostics.service';
import { RuffWasmService } from '../../../../shared/ruff-linter/services/ruff-wasm.service';
import { CodeEditorComponent } from './code-editor.component';

describe('CodeEditorComponent', () => {
    let fixture: ComponentFixture<CodeEditorComponent>;
    // The signed-in user, with the code preferences they stored; the rest of their preferences are the defaults.
    const currentUser = signal<{ id: number; preferences: { code: Partial<CodeDefaults> } }>({
        id: 1,
        preferences: { code: {} },
    });

    beforeEach(() => {
        TestBed.configureTestingModule({
            imports: [CodeEditorComponent],
            providers: [
                { provide: ProfileService, useValue: { currentUserSignal: currentUser } },
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
            ],
        });
        // Monaco does not run in jsdom: render its host element as an unknown custom element instead.
        TestBed.overrideComponent(CodeEditorComponent, {
            remove: { imports: [MonacoEditorModule, FormsModule] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(CodeEditorComponent);
    });

    function query(selector: string): HTMLElement | null {
        return fixture.debugElement.query(By.css(selector))?.nativeElement ?? null;
    }

    it('fills its host with no expand icon by default', () => {
        fixture.detectChanges();

        expect(fixture.nativeElement.classList.contains('fixed-height')).toBe(false);
        expect(query('.editor-container')?.style.height).toBe('');
        expect(query('app-icon-button[icon="editor-expand"]')).toBeNull();
    });

    it('uses an opt-in fixed height with no resize handle', () => {
        fixture.componentRef.setInput('editorHeight', 220);
        fixture.detectChanges();

        expect(fixture.nativeElement.classList.contains('fixed-height')).toBe(true);
        expect(query('.editor-container')?.style.height).toBe('220px');
        expect(query('.editor-resize-handle')).toBeNull();
    });

    it('emits expand from the header icon when allowed', () => {
        const expand = vi.fn();
        fixture.componentInstance.expand.subscribe(expand);
        fixture.componentRef.setInput('allowExpand', true);
        fixture.detectChanges();

        fixture.debugElement.query(By.css('app-icon-button[icon="editor-expand"]')).triggerEventHandler('onClick');

        expect(expand).toHaveBeenCalledTimes(1);
    });

    it('renders the default header with the inline entrypoint and icon buttons', () => {
        fixture.componentRef.setInput('allowExpand', true);
        fixture.detectChanges();

        expect(query('.editor-header')?.classList.contains('editor-header--compact')).toBe(false);
        expect(query('.editor-title .entrypoint-main')?.textContent?.trim()).toBe('(entrypoint "main")');
        expect(query('.editor-subtitle')).toBeNull();
        expect(query('app-icon-button[icon="copy"]')).not.toBeNull();
        expect(query('app-icon-button[icon="editor-expand"]')).not.toBeNull();
        expect(query('button.action-icon')).toBeNull();
    });

    it('leaves Copy and Expand to a host that draws its own header buttons', () => {
        fixture.componentRef.setInput('allowExpand', true);
        fixture.componentRef.setInput('ownHeaderActions', false);
        fixture.detectChanges();

        expect(query('app-icon-button[icon="copy"]')).toBeNull();
        expect(query('app-icon-button[icon="editor-expand"]')).toBeNull();
    });

    it('titles the default header as the host asks, without the entrypoint', () => {
        fixture.componentRef.setInput('headerTitle', 'Python node template');
        fixture.detectChanges();

        expect(query('.editor-title')?.textContent?.trim()).toBe('Python node template');
        expect(query('.entrypoint-main')).toBeNull();
    });

    describe('compact header', () => {
        function actionButtons(): HTMLButtonElement[] {
            return fixture.debugElement
                .queryAll(By.css('.right-section button.action-icon'))
                .map((button) => button.nativeElement as HTMLButtonElement);
        }

        beforeEach(() => {
            fixture.componentRef.setInput('compactHeader', true);
        });

        it('renders the JSON editor header look: muted subtitle and bare svg action icons', () => {
            fixture.componentRef.setInput('allowExpand', true);
            fixture.detectChanges();

            expect(query('.editor-header')?.classList.contains('editor-header--compact')).toBe(true);
            expect(query('.editor-title')?.textContent?.trim()).toBe('Python3');
            expect(query('.left-section > .editor-subtitle')?.textContent?.trim()).toBe('(entrypoint "main")');
            expect(query('.entrypoint-main')).toBeNull();
            expect(query('app-icon-button')).toBeNull();

            const [copyButton, expandButton] = actionButtons();
            expect(copyButton.getAttribute('aria-label')).toBe('Copy code');
            expect(copyButton.querySelector('app-svg-icon[icon="copy"]')?.getAttribute('size')).toBe('1rem');
            expect(expandButton.getAttribute('aria-label')).toBe('Expand editor');
            expect(expandButton.querySelector('app-svg-icon[icon="editor-expand"]')?.getAttribute('size')).toBe(
                '0.875rem'
            );
        });

        it('keeps the actions as keyboard-reachable buttons that copy and expand', () => {
            const expand = vi.fn();
            const copyCode = vi.spyOn(fixture.componentInstance, 'copyCode').mockImplementation(() => {});
            fixture.componentInstance.expand.subscribe(expand);
            fixture.componentRef.setInput('allowExpand', true);
            fixture.componentRef.setInput('expandLabel', 'Swap with test payload');
            fixture.detectChanges();

            const [copyButton, expandButton] = actionButtons();
            expect(copyButton.type).toBe('button');
            expect(expandButton.getAttribute('aria-label')).toBe('Swap with test payload');

            copyButton.click();
            expandButton.click();

            expect(copyCode).toHaveBeenCalledTimes(1);
            expect(expand).toHaveBeenCalledTimes(1);
        });

        it('shows only the copy action unless expand is allowed, also when read-only', () => {
            fixture.componentInstance.readOnly = true;
            fixture.detectChanges();

            expect(actionButtons().map((button) => button.getAttribute('aria-label'))).toEqual(['Copy code']);
        });

        describe('opt-in action', () => {
            function actionTooltip(button: HTMLButtonElement): string {
                return fixture.debugElement
                    .queryAll(By.css('.right-section button.action-icon'))
                    .find((element) => element.nativeElement === button)!
                    .injector.get(MatTooltip).message;
            }

            beforeEach(() => {
                fixture.componentRef.setInput('allowExpand', true);
                fixture.componentRef.setInput('actionIcon', 'play-outline');
                fixture.componentRef.setInput('actionLabel', 'Run python code');
            });

            it('renders the action before copy and expand, sized and styled like copy', () => {
                fixture.detectChanges();

                const [actionButton, copyButton, expandButton] = actionButtons();
                expect(actionButton.getAttribute('aria-label')).toBe('Run python code');
                expect(actionButton.className).toBe(copyButton.className);
                expect(actionButton.querySelector('use')?.getAttribute('href')).toBe('#icon-play-outline');
                expect(actionButton.querySelector('app-svg-icon')?.getAttribute('size')).toBe('1rem');
                expect(copyButton.getAttribute('aria-label')).toBe('Copy code');
                expect(expandButton.getAttribute('aria-label')).toBe('Expand editor');
                expect(actionButton.getAttribute('aria-disabled')).toBe('false');
                expect(actionTooltip(actionButton)).toBe('Run python code');
            });

            it('emits action on click', () => {
                const action = vi.fn();
                fixture.componentInstance.action.subscribe(action);
                fixture.detectChanges();

                actionButtons()[0].click();

                expect(action).toHaveBeenCalledTimes(1);
            });

            it('is aria-disabled but focusable while disabled, shows why, and does not emit', () => {
                const action = vi.fn();
                fixture.componentInstance.action.subscribe(action);
                fixture.componentRef.setInput('actionDisabledReason', 'Save the graph first');
                fixture.detectChanges();

                const [actionButton] = actionButtons();
                actionButton.click();

                expect(actionButton.getAttribute('aria-disabled')).toBe('true');
                expect(actionButton.disabled).toBe(false);
                expect(actionButton.getAttribute('aria-label')).toBe('Run python code');
                expect(actionTooltip(actionButton)).toBe('Save the graph first');
                expect(action).not.toHaveBeenCalled();
            });

            it('is not rendered without a label', () => {
                fixture.componentRef.setInput('actionLabel', null);
                fixture.detectChanges();

                expect(query('use[href="#icon-play-outline"]')).toBeNull();
                expect(actionButtons().map((button) => button.getAttribute('aria-label'))).toEqual([
                    'Copy code',
                    'Expand editor',
                ]);
            });

            it('is not rendered in the default header', () => {
                fixture.componentRef.setInput('compactHeader', false);
                fixture.detectChanges();

                expect(query('use[href="#icon-play-outline"]')).toBeNull();
                expect(query('app-icon-button[icon="play-outline"]')).toBeNull();
            });
        });
    });

    describe('secret completions', () => {
        interface CompletionSuggestion {
            label: string;
            detail: string;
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

        function suggestionsFor(secretNames: string[], inputMapKeys: string[] = []): CompletionSuggestion[] {
            fixture.componentRef.setInput('secretNames', secretNames);
            fixture.componentRef.setInput('inputMapKeys', inputMapKeys);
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

        function labels(suggestions: CompletionSuggestion[]): string[] {
            return suggestions.map((suggestion) => suggestion.label);
        }

        it('inserts a plain get_secret call for an allowed name', () => {
            const [suggestion] = suggestionsFor(['api_key']);

            expect(suggestion.label).toBe('api_key');
            expect(suggestion.insertText).toBe('get_secret("api_key")');
            expect(suggestion.detail).toBe('get_secret("api_key")');
        });

        it('offers a name with non-Latin letters, spaces, dashes and dots', () => {
            const [suggestion] = suggestionsFor(['Ключ API-v2.0']);

            expect(suggestion.insertText).toBe('get_secret("Ключ API-v2.0")');
        });

        // Stored before the secret-name rule existed: inside an f-string `{…}` runs as code, a quote ends the string.
        it.each([
            ['an f-string expression', "{__import__('os')}"],
            ['an operator', 'a+b'],
            ['quotes and parentheses', 'x") or y("'],
        ])('does not offer a legacy name with %s', (_case, legacyName) => {
            expect(labels(suggestionsFor(['api_key', legacyName]))).toEqual(['api_key']);
        });

        it('still offers Input List arguments when no secret name is allowed', () => {
            expect(labels(suggestionsFor(['a+b'], ['city']))).toEqual(['city']);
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

        it('code editor uses my font size and word wrap over its own', () => {
            currentUser.set({
                id: 1,
                preferences: { code: { editor_font_size: 18, editor_word_wrap: false } },
            });

            const options = startEditor();

            expect(options).toMatchObject({ fontSize: 18, wordWrap: 'off' });
            expect(options).not.toHaveProperty('minimap');
            expect(options.readOnly).toBe(false);
        });

        it('takes a preference changed while it is open', () => {
            currentUser.set({ id: 1, preferences: { code: {} } });
            const options = startEditor();
            expect(options.fontSize).toBeUndefined();
            expect(options.wordWrap).toBe('on');

            currentUser.set({ id: 1, preferences: { code: { editor_font_size: 14 } } });
            fixture.detectChanges();

            expect(options.fontSize).toBe(14);
        });
    });

    it('renders no action by default', () => {
        fixture.componentRef.setInput('compactHeader', true);
        fixture.detectChanges();

        expect(query('use[href="#icon-play-outline"]')).toBeNull();
        expect(query('.right-section button.action-icon')?.getAttribute('aria-label')).toBe('Copy code');
    });

    // The frame of the flow editor's version diff is opt-in: it is drawn only under the class the field mark puts
    // on itself. A bare editor, as in the tools dialog, has no marked ancestor.
    it('is not inside a marked field on its own, so it draws no mark frame', () => {
        fixture.detectChanges();

        expect(fixture.nativeElement.closest('.diff-value-marked')).toBeNull();
    });
});
