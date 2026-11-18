import { Component, computed, input, signal } from '@angular/core';
import { AppSvgIconComponent } from '@shared/components';

import { MarketSkippedEntry, MarketSkippedEntryProblem } from '../../models/market.model';

/** One skipped entry as the list shows it. */
interface SkippedEntryItem {
    label: string;
    problems: string[];
}

let nextDetailsId = 0;

/**
 * The index entries a market source's last good sync left out: a warning line that opens the list of them, each with
 * its problems. Everything is shown as text: it comes from the market.
 */
@Component({
    selector: 'app-market-skipped-entries',
    imports: [AppSvgIconComponent],
    templateUrl: './market-skipped-entries.component.html',
    styleUrl: './market-skipped-entries.component.scss',
})
export class MarketSkippedEntriesComponent {
    /** How many entries were left out; can be more than `entries` holds. */
    readonly totalCount = input.required<number>();
    readonly entries = input.required<readonly MarketSkippedEntry[]>();

    protected readonly isExpanded = signal(false);
    protected readonly summary = computed(() => skippedSummary(this.totalCount()));
    protected readonly items = computed(() => this.entries().map(toItem));
    protected readonly unlistedCount = computed(() => Math.max(0, this.totalCount() - this.entries().length));

    protected readonly detailsId = `market-skipped-entries-${nextDetailsId++}`;

    protected toggle(): void {
        this.isExpanded.update((isExpanded) => !isExpanded);
    }
}

function skippedSummary(count: number): string {
    return count === 1
        ? '1 entry skipped: it needs a newer EpicStaff or is invalid'
        : `${count} entries skipped: they need a newer EpicStaff or are invalid`;
}

function toItem(entry: MarketSkippedEntry): SkippedEntryItem {
    return { label: entryLabel(entry), problems: entry.problems.map(problemText) };
}

/** `whole_plugin` says what was left out; `version` is only what the index wrote, and may be unreadable. */
function entryLabel(entry: MarketSkippedEntry): string {
    const plugin = entry.plugin_id ?? 'Unnamed entry';
    if (entry.whole_plugin) return `${plugin} (all versions)`;
    if (entry.version === null) return `${plugin} (unreadable version)`;
    return entry.plugin_id === null ? `${plugin}, version ${entry.version}` : `${plugin}@${entry.version}`;
}

function problemText(problem: MarketSkippedEntryProblem): string {
    return `${problem.loc}: ${problem.message}`;
}
