import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { CodeDefaults } from '@shared/models';
import type { editor as MonacoEditor } from 'monaco-editor';

import { ProfileService } from '../../../services/auth/profile.service';
import { CodeDiffLanguage, CodeDiffViewComponent } from './code-diff-view.component';
import { DiffEditorStubComponent, renderCodeDiffViewWithStubEditor } from './code-diff-view.testing';

/** A panel showing one code change; it hands the view a new change object whenever it is told to. */
@Component({
    imports: [CodeDiffViewComponent],
    template: `@if (language(); as language) {
            <app-code-diff-view
                [current]="change().current"
                [version]="change().version"
                [language]="language"
            />
        } @else {
            <app-code-diff-view
                [current]="change().current"
                [version]="change().version"
            />
        }`,
})
class PanelComponent {
    readonly change = signal({ current: 'a = 1\n', version: 'a = 2\n' });
    /** Not given: the view's own default. */
    readonly language = signal<CodeDiffLanguage | null>(null);
}

let fixture: ComponentFixture<PanelComponent>;
// The signed-in user: the editor takes the font size, word wrap and minimap of their code preferences.
const currentUser = signal<{ id: number; preferences: { code: Partial<CodeDefaults> } }>({
    id: 1,
    preferences: { code: {} },
});

function render(language: CodeDiffLanguage | null = null): void {
    TestBed.configureTestingModule({
        providers: [{ provide: ProfileService, useValue: { currentUserSignal: currentUser } }],
    });
    renderCodeDiffViewWithStubEditor();
    fixture = TestBed.createComponent(PanelComponent);
    fixture.componentInstance.language.set(language);
    fixture.detectChanges();
}

function show(current: string, version: string): void {
    fixture.componentInstance.change.set({ current, version });
    fixture.detectChanges();
}

const diffEditor = (): DiffEditorStubComponent =>
    fixture.debugElement.query(By.directive(DiffEditorStubComponent)).componentInstance;

describe('CodeDiffViewComponent', () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        currentUser.set({ id: 1, preferences: { code: {} } });
    });

    it('compares the current canvas code (original) with the version code (modified), as Python', () => {
        render();

        expect(diffEditor().originalModel()).toEqual({ code: 'a = 1\n', language: 'python' });
        expect(diffEditor().modifiedModel()).toEqual({ code: 'a = 2\n', language: 'python' });
    });

    it('highlights both sides as JSON when given that language', () => {
        render('json');

        expect(diffEditor().originalModel()).toEqual({ code: 'a = 1\n', language: 'json' });
        expect(diffEditor().modifiedModel()).toEqual({ code: 'a = 2\n', language: 'json' });
    });

    it('shows an inline, read-only diff that keeps whitespace changes and folds unchanged blocks', () => {
        render();

        expect(diffEditor().options()).toMatchObject({
            renderSideBySide: false,
            useInlineViewWhenSpaceIsLimited: false,
            readOnly: true,
            originalEditable: false,
            ignoreTrimWhitespace: false,
            hideUnchangedRegions: { enabled: true },
            theme: 'vs-dark',
        });
    });

    it('builds the editor again only when one of the two codes changes', () => {
        render();
        expect(diffEditor().builds()).toBe(1);

        // The panel hands over a new change with the same codes, e.g. after an unrelated field changed.
        show('a = 1\n', 'a = 2\n');
        expect(diffEditor().builds()).toBe(1);

        show('a = 1\n', 'a = 3\n');
        expect(diffEditor().builds()).toBe(2);
        expect(diffEditor().modifiedModel()?.code).toBe('a = 3\n');
    });

    /** Replaces the browser's ResizeObserver: what each one is told to call on a resize, and which were stopped. */
    function fakeResizeObservers(): { resized: (() => void)[]; disconnected: () => number } {
        const resized: (() => void)[] = [];
        let disconnected = 0;
        vi.stubGlobal(
            'ResizeObserver',
            class {
                constructor(callback: () => void) {
                    resized.push(callback);
                }
                observe(): void {}
                disconnect(): void {
                    disconnected++;
                }
            }
        );
        return { resized, disconnected: () => disconnected };
    }

    it('lays the editor out again when the view is resized, also after a rebuild', () => {
        const { resized } = fakeResizeObservers();
        render();
        const firstEditor = { layout: vi.fn(), updateOptions: vi.fn(), onDidDispose: vi.fn() };
        const rebuiltEditor = { layout: vi.fn(), updateOptions: vi.fn(), onDidDispose: vi.fn() };

        diffEditor().onInit.emit(firstEditor as unknown as MonacoEditor.IStandaloneDiffEditor);
        diffEditor().onInit.emit(rebuiltEditor as unknown as MonacoEditor.IStandaloneDiffEditor);
        resized.forEach((callback) => callback());

        expect(resized).toHaveLength(1);
        expect(rebuiltEditor.layout).toHaveBeenCalledTimes(1);
        expect(firstEditor.layout).not.toHaveBeenCalled();
    });

    it("gives each built editor the user's font size, word wrap and minimap", () => {
        fakeResizeObservers();
        currentUser.set({ id: 1, preferences: { code: { editor_font_size: 18, editor_minimap: true } } });
        render();
        const options: MonacoEditor.IDiffEditorOptions = {};
        const editor = {
            layout: vi.fn(),
            updateOptions: (next: MonacoEditor.IDiffEditorOptions) => Object.assign(options, next),
            onDidDispose: vi.fn(),
        };

        diffEditor().onInit.emit(editor as unknown as MonacoEditor.IStandaloneDiffEditor);

        expect(options).toMatchObject({ fontSize: 18, wordWrap: 'on', minimap: { enabled: true } });
    });

    it('stops watching its size when it is removed', () => {
        const { disconnected } = fakeResizeObservers();
        render();
        diffEditor().onInit.emit({
            layout: vi.fn(),
            updateOptions: vi.fn(),
            onDidDispose: vi.fn(),
        } as unknown as MonacoEditor.IStandaloneDiffEditor);

        fixture.destroy();

        expect(disconnected()).toBe(1);
    });
});
