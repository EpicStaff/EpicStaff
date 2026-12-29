import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, inject, Signal } from '@angular/core';
import { ButtonComponent, DialogShellComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';

import { GetGraphLightRequest } from '../../../../features/flows/models/graph.model';
import { EditorActionId } from '../../../core/keymap/editor-actions';
import { CustomShortcut } from '../../../core/keymap/shortcut-resolution';
import { ShortcutEditorComponent } from '../shortcut-editor/shortcut-editor.component';

/** What the dialog edits: a new shortcut (neither `shortcut` nor `keyAction`), an additional one, or an action's key. */
export interface ShortcutEditorDialogData {
    readonly title: string;
    readonly shortcut: CustomShortcut | null;
    readonly keyAction: EditorActionId | null;
    /** Live: the flows can still be loading when the dialog opens. */
    readonly flows: Signal<readonly GetGraphLightRequest[]>;
    readonly currentFlowId: number | null;
}

/**
 * The shortcut editor of the settings page in a dialog, so the list under it does not move while a key is recorded.
 * The editor owns Save, Cancel, Enter and Escape (Escape while recording only stops the recording); the dialog closes
 * when the editor does, or from its close button.
 */
@Component({
    selector: 'app-shortcut-editor-dialog',
    templateUrl: './shortcut-editor-dialog.component.html',
    styleUrls: ['./shortcut-editor-dialog.component.scss'],
    imports: [DialogShellComponent, ButtonComponent, ShortcutEditorComponent, EnterSubmitDirective],
})
export class ShortcutEditorDialogComponent {
    /** The id of the dialog's title, which names the dialog (the opener passes it as `ariaLabelledBy`). */
    static readonly titleId = 'shortcut-editor-dialog-title';

    protected readonly data = inject<ShortcutEditorDialogData>(DIALOG_DATA);

    private readonly dialogRef = inject(DialogRef);

    protected close(): void {
        this.dialogRef.close();
    }
}
