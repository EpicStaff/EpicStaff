import {
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
    ActivateButtonComponent,
    ButtonComponent,
    ColumnResizeDividerComponent,
    ConfirmationDialogService,
    createColumnWidthState,
} from '@shared/components';
import {
    DEFAULT_PYTHON_NODE_CODE,
    MAX_EDITOR_FONT_SIZE,
    MIN_EDITOR_FONT_SIZE,
    MONACO_DEFAULT_FONT_SIZE,
    MONACO_DEFAULT_FONT_SIZE_MAC,
} from '@shared/constants';

import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { CodeEditorComponent } from '../../../../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { confirmResetToDefaults } from '../../settings-section/confirm-reset-to-defaults';
import { NumberPreference, SettingsNumberInputComponent } from '../../settings-section/settings-number-input.component';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';

/** The longest Python node template the server accepts. */
const PYTHON_TEMPLATE_MAX_LENGTH = 20000;

/** Tall enough for a short function and its imports; a longer template scrolls, or the editor is expanded. */
const TEMPLATE_EDITOR_HEIGHT = 240;

/** Where this browser keeps whether the template's editor was left expanded, to open it the same way next time. */
const TEMPLATE_EXPANDED_STORAGE_KEY = 'settings-code-template-expanded';

let nextCodeSectionId = 0;

/** Monaco's default size differs by OS, so an empty field names it instead of showing a number; the hint gives it. */
const EDITOR_FONT_SIZE: NumberPreference<'editor_font_size'> = {
    key: 'editor_font_size',
    label: 'Font size',
    hint: `The size of the text in code editors, in pixels. Empty: ${MONACO_DEFAULT_FONT_SIZE}, or ${MONACO_DEFAULT_FONT_SIZE_MAC} on a Mac`,
    appDefault: null,
    emptyLabel: 'Editor default',
    min: MIN_EDITOR_FONT_SIZE,
    max: MAX_EDITOR_FONT_SIZE,
};

/**
 * Settings → Code: the code new Python nodes start with and how code editors show code. Its preferences are stored in
 * the `code` section; "Reset to defaults" in the header clears them all at once.
 */
@Component({
    selector: 'app-code-section',
    host: {
        '[class.code-section--expanded]': 'isTemplateExpanded()',
        // Expanded, the settings keep to the width the divider gives them; the editor takes the rest.
        '[style.--settings-column-width.px]': 'isTemplateExpanded() ? settingsColumnWidth.width() : null',
    },
    templateUrl: './code-section.component.html',
    styleUrls: ['./code-section.component.scss'],
    imports: [
        ActivateButtonComponent,
        ButtonComponent,
        ColumnResizeDividerComponent,
        CodeEditorComponent,
        SettingsNumberInputComponent,
        SettingsRowComponent,
        SettingsSectionComponent,
    ],
})
export class CodeSectionComponent {
    private readonly templateEditor = viewChild.required<CodeEditorComponent>('templateEditor');

    // Declared first: the fields below read it as they are created.
    private readonly preferencesService = inject(UserPreferencesService);

    /** This section's own box: beside the expanded editor it is the column the divider resizes. */
    protected readonly hostElement = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
    /**
     * Width of the settings beside the expanded editor, kept in this browser as the node panels keep theirs. Double
     * click on the divider brings the default back.
     */
    protected readonly settingsColumnWidth = createColumnWidthState('settings-code-template', 520);

    protected readonly code = this.preferencesService.section('code');

    /** The template the editor shows: the stored one or the app default, or the text the user is still editing. */
    protected readonly templateText = signal(this.code().python_template ?? DEFAULT_PYTHON_NODE_CODE);
    protected readonly templateTooLong = computed(() => this.templateText().length > PYTHON_TEMPLATE_MAX_LENGTH);
    /** Whether the template's editor takes the right half of the page at its full height. */
    protected readonly isTemplateExpanded = signal(readTemplateExpanded());
    protected readonly hasOverrides = computed(() => {
        const code = this.code();
        return code.python_template !== null || code.editor_font_size !== null;
    });

    /**
     * Shows the template in effect, also after a failed save brings the stored one back. Text the user is still
     * editing stays: an emptied editor, the default typed out, or a template too long is not overwritten.
     */
    private readonly showTemplateInEffect = effect(() => {
        const stored = this.code().python_template;
        untracked(() => {
            if (this.templateTooLong()) return;
            if (storedTemplateOf(this.templateText()) !== stored) {
                this.templateText.set(stored ?? DEFAULT_PYTHON_NODE_CODE);
            }
        });
    });

    protected readonly templateLabel = 'Python node template';
    protected readonly templateHint = 'Your template needs a main function — new Python nodes call it.';
    protected readonly templateLabelId = `python-template-label-${++nextCodeSectionId}`;
    protected readonly templateHintId = `python-template-hint-${nextCodeSectionId}`;
    protected readonly templateErrorId = `python-template-error-${nextCodeSectionId}`;
    protected readonly templateDefaultNoteId = `python-template-default-${nextCodeSectionId}`;
    protected readonly templateLengthError = `Enter at most ${PYTHON_TEMPLATE_MAX_LENGTH} characters`;
    protected readonly templateEditorHeight = TEMPLATE_EDITOR_HEIGHT;
    protected readonly editorFontSize = EDITOR_FONT_SIZE;

    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly destroyRef = inject(DestroyRef);

    /** The hint, the "Default" note while the app default applies, and the error while the template is too long. */
    protected readonly templateDescribedBy = computed(() =>
        [
            this.templateHintId,
            this.code().python_template === null ? this.templateDefaultNoteId : null,
            this.templateTooLong() ? this.templateErrorId : null,
        ]
            .filter((id) => id !== null)
            .join(' ')
    );

    /** Saves each edit (the preferences debounce the saves); a template too long is marked and not saved. */
    protected editTemplate(text: string): void {
        this.templateText.set(text);
        if (this.templateTooLong()) return;
        const stored = storedTemplateOf(text);
        if (stored !== this.code().python_template) {
            this.preferencesService.patchSection('code', { python_template: stored });
        }
    }

    protected toggleTemplateExpanded(): void {
        const expanded = !this.isTemplateExpanded();
        this.isTemplateExpanded.set(expanded);
        try {
            localStorage.setItem(TEMPLATE_EXPANDED_STORAGE_KEY, String(expanded));
        } catch {
            // localStorage unavailable (quota exceeded, private mode): the editor still expands, until a reload.
        }
    }

    protected resetTemplate(): void {
        this.templateText.set(DEFAULT_PYTHON_NODE_CODE);
        this.preferencesService.patchSection('code', { python_template: null });
        // The reset button is disabled now; without this the focus would drop to the top of the page.
        this.templateEditor().focus();
    }

    protected saveEditorFontSize(value: number | null): void {
        this.preferencesService.patchSection('code', { editor_font_size: value });
    }

    protected confirmReset(): void {
        confirmResetToDefaults(
            this.confirmationDialog,
            'New Python nodes start with the app default code again, and code editors go back to their default font size.'
        )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.resetToDefaults());
    }

    /** Clears every setting in one save. */
    private resetToDefaults(): void {
        this.templateText.set(DEFAULT_PYTHON_NODE_CODE);
        this.preferencesService.patchSection('code', {
            python_template: null,
            editor_font_size: null,
        });
        // "Reset to defaults" hides now; without this the focus would drop to the top of the page.
        this.templateEditor().focus();
    }
}

/** The editor was left expanded in this browser; collapsed when nothing is kept or storage cannot be read. */
function readTemplateExpanded(): boolean {
    try {
        return localStorage.getItem(TEMPLATE_EXPANDED_STORAGE_KEY) === 'true';
    } catch {
        return false;
    }
}

/** What an edited template stores: `null` for a blank template or the app default itself, so it keeps following it. */
function storedTemplateOf(text: string): string | null {
    return text.trim() === '' || text === DEFAULT_PYTHON_NODE_CODE ? null : text;
}
