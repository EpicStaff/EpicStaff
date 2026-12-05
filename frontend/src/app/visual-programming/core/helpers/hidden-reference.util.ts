import { SelectItem } from '@shared/components';

/** Why a saved reference the user can't see is locked, e.g. "You don't have access to this agent". */
export function hiddenReferenceReason(kind: string): string {
    return `You don't have access to this ${kind}`;
}

/**
 * The options of a reference picker plus the reference the node saved, when the options lack it: shown by `name`
 * (from the node's `reference_names`), locked so it can't be picked again, its id kept so the save sends it
 * unchanged. Once the node saves another reference it is gone. Nothing is added while the options load, for a
 * listed or unsaved reference, or without a name.
 */
export function withSavedReference<T>(
    items: SelectItem<T>[],
    saved: { value: T | null | undefined; name: string | null | undefined; reason: string },
    optionsLoaded: boolean
): SelectItem<T>[] {
    const { value, name, reason } = saved;
    if (!optionsLoaded || value == null || !name || items.some((item) => item.value === value)) return items;
    return [...items, { name, value, icon: 'lock', disabled: true, tip: reason }];
}
