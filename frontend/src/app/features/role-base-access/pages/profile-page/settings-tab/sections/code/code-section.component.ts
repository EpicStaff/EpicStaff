import { Component, computed, DestroyRef, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ButtonComponent, ConfirmationDialogService, ToggleSwitchComponent } from '@shared/components';
import {
    DEFAULT_MCP_INIT_TIMEOUT,
    DEFAULT_MCP_TIMEOUT,
    DEFAULT_PYTHON_NODE_CODE,
    MAX_EDITOR_FONT_SIZE,
    MCP_INIT_TIMEOUT_MAX,
    MCP_INIT_TIMEOUT_MIN,
    MCP_TIMEOUT_MAX,
    MCP_TIMEOUT_MIN,
    MIN_EDITOR_FONT_SIZE,
    MONACO_DEFAULT_FONT_SIZE,
    MONACO_DEFAULT_FONT_SIZE_MAC,
} from '@shared/constants';
import { DEFAULT_USER_PREFERENCES } from '@shared/models';

import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { CodeEditorComponent } from '../../../../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { confirmResetToDefaults } from '../../settings-section/confirm-reset-to-defaults';
import { NumberPreference, SettingsNumberInputComponent } from '../../settings-section/settings-number-input.component';
import { SettingsResettableFieldComponent } from '../../settings-section/settings-resettable-field.component';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';

/** The longest Python node template the server accepts. */
const PYTHON_TEMPLATE_MAX_LENGTH = 20000;

/** Tall enough for a short function and its imports; a longer template scrolls. */
const TEMPLATE_EDITOR_HEIGHT = 240;

let nextCodeSectionId = 0;

type McpTimeoutKey = 'mcp_timeout' | 'mcp_init_timeout';
type EditorToggleKey = 'editor_word_wrap' | 'editor_minimap';

interface EditorToggle {
    readonly key: EditorToggleKey;
    readonly label: string;
    readonly hint: string;
}

const CODE_DEFAULTS = DEFAULT_USER_PREFERENCES.code;

const MCP_TIMEOUTS: readonly NumberPreference<McpTimeoutKey>[] = [
    {
        key: 'mcp_timeout',
        label: 'MCP request timeout (seconds)',
        hint: 'How long a new MCP tool waits for the answer to a request',
        appDefault: DEFAULT_MCP_TIMEOUT,
        min: MCP_TIMEOUT_MIN,
        max: MCP_TIMEOUT_MAX,
    },
    {
        key: 'mcp_init_timeout',
        label: 'MCP connection timeout (seconds)',
        hint: 'How long a new MCP tool waits for its server session to start',
        appDefault: DEFAULT_MCP_INIT_TIMEOUT,
        min: MCP_INIT_TIMEOUT_MIN,
        max: MCP_INIT_TIMEOUT_MAX,
    },
];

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

const EDITOR_TOGGLES: readonly EditorToggle[] = [
    {
        key: 'editor_word_wrap',
        label: 'Word wrap',
        hint: 'Wrap long lines instead of scrolling sideways',
    },
    {
        key: 'editor_minimap',
        label: 'Minimap',
        hint: 'Show an overview of the code at the right edge of the editor',
    },
];

/**
 * Settings → Code: the code new Python nodes start with, the timeouts of new MCP tools, and how code editors show
 * code. Its preferences are stored in the `code` section; "Reset to defaults" in the header clears them all at once.
 */
@Component({
    selector: 'app-code-section',
    templateUrl: './code-section.component.html',
    styleUrls: ['./code-section.component.scss'],
    imports: [
        ButtonComponent,
        CodeEditorComponent,
        SettingsNumberInputComponent,
        SettingsResettableFieldComponent,
        SettingsRowComponent,
        SettingsSectionComponent,
        ToggleSwitchComponent,
    ],
})
export class CodeSectionComponent {
    private readonly templateEditor = viewChild.required<CodeEditorComponent>('templateEditor');

    // Declared first: the fields below read it as they are created.
    private readonly preferencesService = inject(UserPreferencesService);

    protected readonly code = this.preferencesService.section('code');

    /** The template the editor shows: the stored one or the app default, or the text the user is still editing. */
    protected readonly templateText = signal(this.code().python_template ?? DEFAULT_PYTHON_NODE_CODE);
    protected readonly templateTooLong = computed(() => this.templateText().length > PYTHON_TEMPLATE_MAX_LENGTH);
    protected readonly hasOverrides = computed(() => {
        const code = this.code();
        return (
            code.python_template !== null ||
            code.mcp_timeout !== null ||
            code.mcp_init_timeout !== null ||
            code.editor_font_size !== null ||
            code.editor_word_wrap !== CODE_DEFAULTS.editor_word_wrap ||
            code.editor_minimap !== CODE_DEFAULTS.editor_minimap
        );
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
    protected readonly templateLabelId = `python-template-label-${++nextCodeSectionId}`;
    protected readonly templateHintId = `python-template-hint-${nextCodeSectionId}`;
    protected readonly templateErrorId = `python-template-error-${nextCodeSectionId}`;
    protected readonly templateLengthError = `Enter at most ${PYTHON_TEMPLATE_MAX_LENGTH} characters`;
    protected readonly templateEditorHeight = TEMPLATE_EDITOR_HEIGHT;
    protected readonly timeouts = MCP_TIMEOUTS;
    protected readonly editorFontSize = EDITOR_FONT_SIZE;
    protected readonly editorToggles = EDITOR_TOGGLES;
    protected readonly editorGroupTitleId = `code-editor-group-title-${nextCodeSectionId}`;

    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly destroyRef = inject(DestroyRef);

    /** The hint, the "Default" note while the app default applies, and the error while the template is too long. */
    protected templateDescribedBy(defaultNoteId: string): string {
        return [
            this.templateHintId,
            this.code().python_template === null ? defaultNoteId : null,
            this.templateTooLong() ? this.templateErrorId : null,
        ]
            .filter((id) => id !== null)
            .join(' ');
    }

    /** Saves each edit (the preferences debounce the saves); a template too long is marked and not saved. */
    protected editTemplate(text: string): void {
        this.templateText.set(text);
        if (this.templateTooLong()) return;
        const stored = storedTemplateOf(text);
        if (stored !== this.code().python_template) {
            this.preferencesService.patchSection('code', { python_template: stored });
        }
    }

    protected resetTemplate(): void {
        this.templateText.set(DEFAULT_PYTHON_NODE_CODE);
        this.preferencesService.patchSection('code', { python_template: null });
        // The reset button hides now; without this the focus would drop to the top of the page.
        this.templateEditor().focus();
    }

    protected saveTimeout(key: McpTimeoutKey, value: number | null): void {
        this.preferencesService.patchSection('code', { [key]: value });
    }

    protected saveEditorFontSize(value: number | null): void {
        this.preferencesService.patchSection('code', { editor_font_size: value });
    }

    protected setEditorToggle(key: EditorToggleKey, checked: boolean): void {
        this.preferencesService.patchSection('code', { [key]: checked });
    }

    protected confirmReset(): void {
        confirmResetToDefaults(
            this.confirmationDialog,
            'New Python nodes and new MCP tools start with the app defaults again, and code editors show code as the app sets it.'
        )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.resetToDefaults());
    }

    /** Clears every setting in one save. */
    private resetToDefaults(): void {
        this.templateText.set(DEFAULT_PYTHON_NODE_CODE);
        this.preferencesService.patchSection('code', {
            python_template: null,
            mcp_timeout: null,
            mcp_init_timeout: null,
            editor_font_size: null,
            editor_word_wrap: CODE_DEFAULTS.editor_word_wrap,
            editor_minimap: CODE_DEFAULTS.editor_minimap,
        });
        // "Reset to defaults" hides now; without this the focus would drop to the top of the page.
        this.templateEditor().focus();
    }
}

/** What an edited template stores: `null` for a blank template or the app default itself, so it keeps following it. */
function storedTemplateOf(text: string): string | null {
    return text.trim() === '' || text === DEFAULT_PYTHON_NODE_CODE ? null : text;
}
