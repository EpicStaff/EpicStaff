import { HttpErrorResponse } from '@angular/common/http';
import { ConfirmationDialogData } from '@shared/components';
import { escapeHtml } from '@shared/utils';

/** A surface connection of the tool that an update would leave without a required setting, as the backend lists it. */
export interface BrokenToolConnection {
    /** The shared or owned surface holding the connection; null for a node's own surface. */
    surface: string | null;
    flow: string | null;
    node: string | null;
    connection: string;
    missing_settings: string[];
}

/** A refused tool update: the broken connections the caller can see, and how many more are in places they can't. */
export interface BrokenToolConnections {
    connections: BrokenToolConnection[];
    hiddenCount: number;
}

const BROKEN_CONNECTIONS_ERROR_CODE = 'tool_update_breaks_connections';

/** The connections a refused tool update would break, or null when the error is something else. */
export function brokenConnectionsOf(error: HttpErrorResponse): BrokenToolConnections | null {
    const body: unknown = error.error;
    if (error.status !== 409 || typeof body !== 'object' || body === null) return null;
    const { code, broken_connections, hidden_count } = body as {
        code?: unknown;
        broken_connections?: unknown;
        hidden_count?: unknown;
    };
    if (code !== BROKEN_CONNECTIONS_ERROR_CODE || !Array.isArray(broken_connections)) return null;
    return {
        connections: broken_connections as BrokenToolConnection[],
        hiddenCount: typeof hidden_count === 'number' ? hidden_count : 0,
    };
}

/**
 * Asks whether to save a tool update that leaves the listed connections without a required setting. Connections in
 * places the user can't see are only counted; when there are no others, the count is all the dialog names. Never
 * an empty list: the backend refuses only when something breaks.
 */
export function buildBrokenConnectionsDialog({
    connections,
    hiddenCount,
}: BrokenToolConnections): ConfirmationDialogData {
    const items = connections.map((connection) => {
        const where = connection.surface
            ? `surface <strong>${escapeHtml(connection.surface)}</strong>`
            : `node <strong>${escapeHtml(connection.node ?? '')}</strong> of flow <strong>${escapeHtml(connection.flow ?? '')}</strong>`;
        const missing = connection.missing_settings.map((name) => escapeHtml(name)).join(', ');
        return `<li><strong>${escapeHtml(connection.connection)}</strong> in ${where}: needs ${missing}</li>`;
    });
    const hiddenPlaces = `${hiddenCount} ${hiddenCount === 1 ? 'place' : 'places'} you can't see`;
    const message = items.length
        ? `This change makes a setting required that these connections don't set:<ul>${items.join('')}${
              hiddenCount ? `<li>… and ${hiddenPlaces}</li>` : ''
          }</ul>`
        : hiddenCount
          ? `This change makes a setting required that connections in ${hiddenPlaces} don't set.`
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
