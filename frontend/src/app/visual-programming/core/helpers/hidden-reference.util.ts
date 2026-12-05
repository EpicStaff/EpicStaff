import { SelectItem } from '@shared/components';

import { NodeModel } from '../models/node.model';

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

/** The id the node holds in a `reference_names` field; a subflow node keeps its flow in `data.id`. */
function referencedId(node: NodeModel, field: string): unknown {
    const data = (node.data ?? {}) as Record<string, unknown>;
    return field === 'subgraph' ? data['id'] : data[field];
}

/**
 * `updated` keeping only the `referenceNames` that still belong to what it references. A name belongs to the id the
 * node was loaded with, so a field `updated` re-points (compared with `previous`) loses it: a node re-pointed in this
 * session to an item the canvas's loaded lists predate would otherwise read as holding a hidden reference.
 */
export function withCurrentReferenceNames<T extends NodeModel>(previous: NodeModel, updated: T): T {
    const names = updated.referenceNames;
    if (!names) return updated;
    const kept = Object.entries(names).filter(
        ([field]) => referencedId(updated, field) === referencedId(previous, field)
    );
    return kept.length === Object.keys(names).length
        ? updated
        : { ...updated, referenceNames: Object.fromEntries(kept) };
}
