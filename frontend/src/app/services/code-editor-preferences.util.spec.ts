import { Injector, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { CodePreferences } from '@shared/models';

import { ProfileService } from './auth/profile.service';
import { CodeEditorPreferenceOptions, followCodeEditorPreferences } from './code-editor-preferences.util';

/** Stands in for a Monaco editor, which does not run in jsdom: keeps the options it was given, and can be disposed. */
class FakeEditor {
    readonly options: Partial<CodeEditorPreferenceOptions> = {};
    private readonly disposeListeners: (() => void)[] = [];

    updateOptions(options: CodeEditorPreferenceOptions): void {
        Object.assign(this.options, options);
    }

    onDidDispose(listener: () => void): { dispose(): void } {
        this.disposeListeners.push(listener);
        return { dispose: () => undefined };
    }

    dispose(): void {
        for (const listener of this.disposeListeners) listener();
    }
}

describe('followCodeEditorPreferences', () => {
    // The signed-in user, with the code preferences they stored; the rest of their preferences are the defaults.
    const currentUser = signal<{ id: number; preferences: { code: Partial<CodePreferences> } }>({
        id: 1,
        preferences: { code: {} },
    });

    beforeEach(() => {
        currentUser.set({ id: 1, preferences: { code: { editor_font_size: 14 } } });
        TestBed.configureTestingModule({
            providers: [{ provide: ProfileService, useValue: { currentUserSignal: currentUser } }],
        });
    });

    function changeFontSize(fontSize: number | null): void {
        currentUser.set({ id: 1, preferences: { code: { editor_font_size: fontSize } } });
        TestBed.tick();
    }

    it('keeps a live editor in step with the preferences', () => {
        const editor = new FakeEditor();
        followCodeEditorPreferences(editor, TestBed.inject(Injector));
        expect(editor.options.fontSize).toBe(14);

        changeFontSize(18);

        expect(editor.options.fontSize).toBe(18);
    });

    // Monaco keeps an option left out of an update, so a reset size has to be passed on as `undefined` (its default).
    it('gives an open editor its default size back when the size is reset', () => {
        const editor = new FakeEditor();
        followCodeEditorPreferences(editor, TestBed.inject(Injector));

        changeFontSize(null);

        expect(editor.options).toHaveProperty('fontSize', undefined);
    });

    // A collapsed JSON field or a rebuilt diff editor disposes its editor while the host stays on the page.
    it('leaves a disposed editor alone while its host lives on', () => {
        const editor = new FakeEditor();
        followCodeEditorPreferences(editor, TestBed.inject(Injector));

        editor.dispose();
        changeFontSize(18);

        expect(editor.options.fontSize).toBe(14);
    });
});
