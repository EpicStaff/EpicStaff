import type { FileAccessDroppedWarning } from '@shared/models';

import type { ToastService } from '../../services/notifications';

// ponytail: a toast names the first few; a list dialog if copies start dropping many at once.
const NAMED_WARNINGS_LIMIT = 3;

/**
 * After a copy (flow, agent, Python tool, MCP tool): tells the user, in one warning toast, about the file access the
 * copy did not keep (`warnings` of the copy response). Says nothing when there is none.
 */
export function showCopyWarnings(
    toast: Pick<ToastService, 'warning'>,
    warnings: readonly FileAccessDroppedWarning[] | undefined
): void {
    if (!warnings?.length) return;
    const named = warnings.slice(0, NAMED_WARNINGS_LIMIT).map((warning) => warning.message);
    const more = warnings.length - named.length;
    const rest = more ? ` … and ${more} more.` : '';
    toast.warning(`The copy did not keep some file access: ${named.join('; ')}.${rest}`);
}
