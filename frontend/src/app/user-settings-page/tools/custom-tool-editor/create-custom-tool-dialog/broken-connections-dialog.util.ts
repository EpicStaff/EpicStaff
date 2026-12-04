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

const BROKEN_CONNECTIONS_ERROR_CODE = 'tool_update_breaks_connections';

/** The connections a refused tool update would break, or null when the error is something else. */
export function brokenConnectionsOf(error: HttpErrorResponse): BrokenToolConnection[] | null {
    const body: unknown = error.error;
    if (error.status !== 409 || typeof body !== 'object' || body === null) return null;
    const { code, broken_connections } = body as { code?: unknown; broken_connections?: unknown };
    if (code !== BROKEN_CONNECTIONS_ERROR_CODE || !Array.isArray(broken_connections)) return null;
    return broken_connections as BrokenToolConnection[];
}

/** Asks whether to save a tool update that leaves the listed connections without a required setting. */
export function buildBrokenConnectionsDialog(connections: readonly BrokenToolConnection[]): ConfirmationDialogData {
    const items = connections.map((connection) => {
        const where = connection.surface
            ? `surface <strong>${escapeHtml(connection.surface)}</strong>`
            : `node <strong>${escapeHtml(connection.node ?? '')}</strong> of flow <strong>${escapeHtml(connection.flow ?? '')}</strong>`;
        const missing = connection.missing_settings.map((name) => escapeHtml(name)).join(', ');
        return `<li><strong>${escapeHtml(connection.connection)}</strong> in ${where}: needs ${missing}</li>`;
    });
    return {
        title: 'Save and break connections?',
        message: `This change makes a setting required that these connections don't set:<ul>${items.join('')}</ul>`,
        cautionTitle: 'Attention',
        caution:
            'Agents using these connections <strong>will fail to run the tool</strong> until the settings are filled in.',
        confirmText: 'Save anyway',
        cancelText: 'Cancel',
        type: 'warning',
    };
}
