import { RestoreWarning } from '../models/graph.model';

/** What a version's warnings are about, for texts that must be true for all of them. */
export interface RestoreWarningKinds {
    /** Storage permissions of the restored code were unticked. */
    capped: boolean;
    /** A model config or secret is in the recycle bin; the node stays linked to it. */
    binned: boolean;
    /** Anything else: the dependency is gone, and the node no longer has it. */
    missing: boolean;
}

const BINNED_TYPES: ReadonlySet<string> = new Set(['config_in_recycle_bin', 'secret_in_recycle_bin']);

export function isCappedWarning(warning: RestoreWarning): boolean {
    return warning.type === 'storage_grant_capped';
}

export function restoreWarningKinds(warnings: readonly RestoreWarning[]): RestoreWarningKinds {
    const isBinned = (warning: RestoreWarning): boolean => BINNED_TYPES.has(warning.type);
    return {
        capped: warnings.some(isCappedWarning),
        binned: warnings.some(isBinned),
        missing: warnings.some((warning) => !isCappedWarning(warning) && !isBinned(warning)),
    };
}
