import { HttpErrorResponse } from '@angular/common/http';
import { ConfirmationDialogData } from '@shared/components';
import { escapeHtml, extractErrorCode, extractErrorContext } from '@shared/utils';

/** A surface connection of the tool that an update would leave without a required setting, as the backend lists it. */
export interface BrokenToolConnection {
    /** The shared or owned surface holding the connection; null for a node's own surface. */
    surface: string | null;
    flow: string | null;
    node: string | null;
    connection: string;
    missing_settings: string[];
}

/** A refused tool update: the broken connections the caller can see, and whether more are in places they can't. */
export interface BrokenToolConnections {
    connections: BrokenToolConnection[];
    hasHiddenBrokenConnections: boolean;
}

const BROKEN_CONNECTIONS_ERROR_CODE = 'tool_update_breaks_connections';

/** The connections a refused tool update would break, or null when the error is something else. */
export function brokenConnectionsOf(error: HttpErrorResponse): BrokenToolConnections | null {
    if (error.status !== 409 || extractErrorCode(error) !== BROKEN_CONNECTIONS_ERROR_CODE) return null;
    const context = extractErrorContext(error);
    const brokenConnections = context?.['broken_connections'];
    if (!Array.isArray(brokenConnections)) return null;
    return {
        connections: brokenConnections as BrokenToolConnection[],
        hasHiddenBrokenConnections: context?.['has_hidden_broken_connections'] === true,
    };
}

/**
 * Asks whether to save a tool update that leaves the listed connections without a required setting. Connections in
 * places the user can't see are only mentioned, never counted; when there are no others, that mention is all the
 * dialog says. Never an empty list: the backend refuses only when something breaks.
 */
export function buildBrokenConnectionsDialog({
    connections,
    hasHiddenBrokenConnections,
}: BrokenToolConnections): ConfirmationDialogData {
    const items = connections.map((connection) => {
        const where = connection.surface
            ? `surface <strong>${escapeHtml(connection.surface)}</strong>`
            : `node <strong>${escapeHtml(connection.node ?? '')}</strong> of flow <strong>${escapeHtml(connection.flow ?? '')}</strong>`;
        const missing = connection.missing_settings.map((name) => escapeHtml(name)).join(', ');
        return `<li><strong>${escapeHtml(connection.connection)}</strong> in ${where}: needs ${missing}</li>`;
    });
    const message = items.length
        ? `This change makes a setting required that these connections don't set:<ul>${items.join('')}${
              hasHiddenBrokenConnections ? "<li>… and some places you don't have access to</li>" : ''
          }</ul>`
        : hasHiddenBrokenConnections
          ? "This change makes a setting required that some connections don't set, in places you don't have access to."
          : "This change makes a setting required that some connections don't set.";
    return {
        title: 'Save and break connections?',
        message,
        cautionTitle: 'Attention',
        caution:
            'Agents using these connections <strong>will fail to run the tool</strong> until the settings are filled in.',
        confirmText: 'Save anyway',
        cancelText: 'Cancel',
        type: 'warning',
    };
}
