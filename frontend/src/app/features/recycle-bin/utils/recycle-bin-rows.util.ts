import { NodeListItem } from '@shared/components';

import { RecycleBinContentGroup, RecycleBinItem } from '../models/recycle-bin.model';

/** A group heading above an opened row's list: its label and how many contents the group holds. */
export interface RecycleBinContentHeading {
    label: string;
    count: number;
}

/** One list of an opened row's contents, with the heading it shows under when the row has groups. */
export interface RecycleBinContentSection {
    /** Nodes 4, Versions 3; `null` when the row has nothing grouped, so its one list stays untitled. */
    heading: RecycleBinContentHeading | null;
    contents: NodeListItem[];
    /** Named contents of this list counted but not sent: what "Show all" can still bring to it. */
    moreCount: number;
    /**
     * Whether the list shows: an untitled list only with named contents (a key-value table's keys are only
     * counted); a group's also when "Show all" can still bring some, so the button is there.
     */
    listed: boolean;
}

/** A row's counts and lists, split by the tab's content groups. */
export interface RecycleBinRowContents {
    /** The count column: every content outside the groups. */
    count: number;
    /** Each group's count, in the order of the groups. */
    groupCounts: number[];
    sections: RecycleBinContentSection[];
}

/**
 * A row expands when it has details or named contents to show. A key-value table's keys are only
 * counted (its Keys column), never listed.
 */
export function isExpandableItem(item: RecycleBinItem): boolean {
    return item.details.length > 0 || item.contents.length > 0;
}

/**
 * Named contents the backend counted but didn't send (it lists at most 100): what "Show all" can still
 * bring. Hidden contents are counted in the total too, but "Show all" never lists them.
 */
export function unlistedContentsCount(item: RecycleBinItem): number {
    return Math.max(0, item.contentsTotal - item.contents.length - item.hiddenContentsCount);
}

/**
 * Splits a row's contents by the tab's groups: each group with any contents gets its own list, after the
 * rest (headed by the count column's label). On a tab with groups every list has its heading, even when the
 * row has only one of them, so the rows read alike; a tab without groups keeps one untitled list. Hidden contents are only counted all kinds together, so they are taken off the ungrouped list's
 * "more": the grouped kinds (a flow's versions) share the item's resource, so a user who sees the item may
 * read them.
 */
export function rowContents(
    item: RecycleBinItem,
    groups: readonly RecycleBinContentGroup[],
    countLabel: string
): RecycleBinRowContents {
    const groupCounts = groups.map((group) => contentsCountOf(item, group.kind));
    const groupedTotal = groupCounts.reduce((sum, count) => sum + count, 0);
    const count = Math.max(0, item.contentsTotal - groupedTotal);
    if (groups.length === 0) {
        const section: RecycleBinContentSection = {
            heading: null,
            contents: item.contents,
            moreCount: unlistedContentsCount(item),
            listed: item.contents.length > 0,
        };
        return { count, groupCounts, sections: [section] };
    }
    const groupedKinds = new Set<string>(groups.map((group) => group.kind));
    const ungrouped = item.contents.filter((content) => !groupedKinds.has(content.nodeType));
    const sections: RecycleBinContentSection[] = [];
    if (count > 0 || ungrouped.length > 0) {
        sections.push(headedSection({ label: countLabel, count }, ungrouped, count - item.hiddenContentsCount));
    }
    groups.forEach((group, index) => {
        const groupCount = groupCounts[index];
        if (groupCount === 0) return;
        const named = item.contents.filter((content) => content.nodeType === group.kind);
        sections.push(headedSection({ label: group.label, count: groupCount }, named, groupCount));
    });
    return { count, groupCounts, sections };
}

/** `nameable`: how many of the section's contents the user may read, sent or not. */
function headedSection(
    heading: RecycleBinContentHeading,
    contents: NodeListItem[],
    nameable: number
): RecycleBinContentSection {
    const moreCount = Math.max(0, nameable - contents.length);
    return { heading, contents, moreCount, listed: contents.length > 0 || moreCount > 0 };
}

function contentsCountOf(item: RecycleBinItem, kind: string): number {
    return item.contentsCounts.find((counted) => counted.kind === kind)?.count ?? 0;
}
