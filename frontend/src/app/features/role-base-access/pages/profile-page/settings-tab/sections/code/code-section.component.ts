import { Component, computed, DestroyRef, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ButtonComponent, ConfirmationDialogService } from '@shared/components';
import {
    DEFAULT_MCP_INIT_TIMEOUT,
    DEFAULT_MCP_TIMEOUT,
    DEFAULT_PYTHON_NODE_CODE,
    MCP_INIT_TIMEOUT_MAX,
    MCP_INIT_TIMEOUT_MIN,
    MCP_TIMEOUT_MAX,
    MCP_TIMEOUT_MIN,
} from '@shared/constants';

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

let nextTemplateId = 0;

type McpTimeoutKey = 'mcp_timeout' | 'mcp_init_timeout';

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

/**
 * Settings → Code: the code new Python nodes start with, and the timeouts of new MCP tools. Its preferences are stored
 * in the `code` section; "Reset to defaults" in the header clears them all at once.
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
        const { python_template, mcp_timeout, mcp_init_timeout } = this.code();
        return python_template !== null || mcp_timeout !== null || mcp_init_timeout !== null;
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
    protected readonly templateLabelId = `python-template-label-${++nextTemplateId}`;
    protected readonly templateHintId = `python-template-hint-${nextTemplateId}`;
    protected readonly templateErrorId = `python-template-error-${nextTemplateId}`;
    protected readonly templateLengthError = `Enter at most ${PYTHON_TEMPLATE_MAX_LENGTH} characters`;
    protected readonly templateEditorHeight = TEMPLATE_EDITOR_HEIGHT;
    protected readonly timeouts = MCP_TIMEOUTS;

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

    protected confirmReset(): void {
        confirmResetToDefaults(
            this.confirmationDialog,
            'New Python nodes and new MCP tools start with the app defaults again.'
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
        });
        // "Reset to defaults" hides now; without this the focus would drop to the top of the page.
        this.templateEditor().focus();
    }
}

/** What an edited template stores: `null` for a blank template or the app default itself, so it keeps following it. */
function storedTemplateOf(text: string): string | null {
    return text.trim() === '' || text === DEFAULT_PYTHON_NODE_CODE ? null : text;
}
