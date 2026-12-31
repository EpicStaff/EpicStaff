import { _IdGenerator } from '@angular/cdk/a11y';
import { Component, computed, inject, input, model } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, WarningNoteComponent } from '@shared/components';
import { AFFECTED_BY_HIDDEN_ACCESS_TEXT } from '@shared/constants';

import {
    FLOW_FILE_ACTION_ICON,
    FLOW_FILE_ACTION_LABEL,
    FLOW_FILE_ACTIONS,
    FlowFileAction,
} from '../../../../core/models/flow-files.model';

/** A file or folder where the flow gives less than is asked: a row of the warning's table. */
export interface MissingFileAccessRow {
    /** A folder's ends with `/`. */
    path: string;
    /** Who asks: surface names in a node's panel, node names in Flow files. */
    askedBy: readonly string[];
    requestedActions: readonly FlowFileAction[];
    /** What the flow gives of `requestedActions`. */
    givenActions: readonly FlowFileAction[];
    affectedByHidden: boolean;
}

/** One of a row's four permission slots: null when the permission is not asked. */
type PermissionSlot = { icon: string; isGiven: boolean; hint: string } | null;

interface ShownRow {
    path: string;
    askedBy: string;
    affectedByHidden: boolean;
    slots: readonly PermissionSlot[];
}

/**
 * A yellow warning whose header (`title`) opens a table of files and folders where the flow gives less than is asked:
 * Resource, Asked by and Asks for, the last with a fixed slot per permission (List, View, Edit, Delete) so the icons
 * line up; an asked permission the flow gives is dimmed. Shared by the node panel's note and the Flow files dialog, so
 * both show the rows alike. Content marked `missingFileAccessHeaderAction` sits at the end of the header; other
 * projected content shows under the table while open.
 */
@Component({
    selector: 'app-missing-file-access-warning',
    imports: [AppSvgIconComponent, MatTooltip, WarningNoteComponent],
    templateUrl: './missing-file-access-warning.component.html',
    styleUrl: './missing-file-access-warning.component.scss',
})
export class MissingFileAccessWarningComponent {
    readonly title = input.required<string>();
    readonly rows = input.required<readonly MissingFileAccessRow[]>();
    readonly open = model(false);

    protected readonly shownRows = computed<ShownRow[]>(() =>
        this.rows().map((row) => ({
            path: row.path,
            askedBy: row.askedBy.join(', '),
            affectedByHidden: row.affectedByHidden,
            slots: FLOW_FILE_ACTIONS.map((action) => permissionSlot(action, row)),
        }))
    );

    protected readonly affectedByHiddenText = AFFECTED_BY_HIDDEN_ACCESS_TEXT;
    /** The table the header's toggle shows and hides. */
    protected readonly tableId = inject(_IdGenerator).getId('missing-file-access-table-');

    protected toggle(): void {
        this.open.update((isOpen) => !isOpen);
    }
}

function permissionSlot(action: FlowFileAction, row: MissingFileAccessRow): PermissionSlot {
    if (!row.requestedActions.includes(action)) return null;
    const isGiven = row.givenActions.includes(action);
    return {
        icon: FLOW_FILE_ACTION_ICON[action],
        isGiven,
        hint: `${FLOW_FILE_ACTION_LABEL[action]} — the flow ${isGiven ? 'gives' : 'does not give'} it`,
    };
}
