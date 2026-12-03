import { computed, effect, Injector, untracked } from '@angular/core';

import { UserPreferencesService } from './auth/user-preferences.service';

/** Monaco options every full code editor takes from the user's preferences. */
export interface CodeEditorPreferenceOptions {
    /**
     * Always given: `undefined` (no size chosen) sets Monaco back to its own default, where a missing key would leave
     * the size the editor had, such as the one the user just reset.
     */
    readonly fontSize: number | undefined;
    readonly wordWrap: 'on' | 'off';
}

/**
 * A live Monaco code editor or diff editor: both take new options through `updateOptions` and say when they are
 * disposed.
 */
export interface PreferenceAwareEditor {
    updateOptions(options: CodeEditorPreferenceOptions): void;
    onDidDispose(listener: () => void): { dispose(): void };
}

/**
 * Gives a live code editor the user's font size and word wrap, over the host's own values for those two keys only,
 * and keeps them in step while the editor lives: a preference changed elsewhere reaches an open editor at once. Call
 * it each time the host gets an editor, after the host's own `updateOptions`, so the user's choice wins. It stops when
 * that editor is disposed (a collapsed field, a rebuilt diff editor) or `injector` is destroyed, whichever comes first.
 *
 * The preferences are looked up here, once an editor exists, not when the host is built: a host whose editor never
 * starts (a collapsed field, a unit test where Monaco does not run) never pulls in the profile they come from.
 */
export function followCodeEditorPreferences(editor: PreferenceAwareEditor, injector: Injector): void {
    const code = injector.get(UserPreferencesService).section('code');
    // The section also holds the Python template, saved as the user types it: only these two keys reach the editor.
    const options = computed<CodeEditorPreferenceOptions>(
        () => {
            const { editor_font_size, editor_word_wrap } = code();
            return {
                fontSize: editor_font_size ?? undefined,
                wordWrap: editor_word_wrap ? 'on' : 'off',
            };
        },
        {
            equal: (previous, next) => previous.fontSize === next.fontSize && previous.wordWrap === next.wordWrap,
        }
    );
    // Applied at once as well: the effect runs on the next change detection, and the editor is already painted.
    editor.updateOptions(untracked(options));
    const following = effect(() => editor.updateOptions(options()), { injector });
    editor.onDidDispose(() => following.destroy());
}
