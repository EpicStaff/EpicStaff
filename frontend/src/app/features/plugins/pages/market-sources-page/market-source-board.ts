import { signal } from '@angular/core';

import { MarketSource } from '../../models/market.model';

/**
 * The market sources as the newest read of each shows them. Answers can arrive out of order (a list asked for before a
 * sync was queued may come back after the sync's own answer), so each answer is applied with the stamp taken when it
 * was asked for, and a source keeps what a later-stamped answer said of it: its row, or that it is gone.
 */
export class MarketSourceBoard {
    private readonly sourcesState = signal<MarketSource[]>([]);
    /** In the server's order: by name, ignoring case. */
    readonly sources = this.sourcesState.asReadonly();

    /** The stamp of the newest answer applied to each source id, removals included. */
    private readonly readStamps = new Map<number, number>();
    private lastStamp = 0;

    /**
     * Take it just before a read is sent, or once a change (a queued sync, an added or removed source) is answered:
     * what the server answers later can only be newer.
     */
    stamp(): number {
        return ++this.lastStamp;
    }

    /** The whole list: sources it leaves out are gone, unless a later answer said otherwise. */
    applyList(stamp: number, listed: MarketSource[]): void {
        const current = new Map(this.sourcesState().map((source) => [source.id, source] as const));
        const listedIds = new Set(listed.map((source) => source.id));
        let next: MarketSource[] = [];
        for (const source of listed) {
            if (this.isNewer(source.id, stamp)) {
                const kept = current.get(source.id);
                if (kept) next.push(kept);
            } else {
                next.push(source);
                this.readStamps.set(source.id, stamp);
            }
        }
        for (const source of current.values()) {
            if (listedIds.has(source.id)) continue;
            if (this.isNewer(source.id, stamp)) next = insertByName(next, source);
            else this.readStamps.set(source.id, stamp);
        }
        this.sourcesState.set(next);
    }

    /** One source as an answer showed it: replaced in place, or added where the server would list it. */
    applySource(stamp: number, source: MarketSource): void {
        if (this.isNewer(source.id, stamp)) return;
        this.readStamps.set(source.id, stamp);
        this.sourcesState.update((sources) =>
            sources.some((listed) => listed.id === source.id)
                ? sources.map((listed) => (listed.id === source.id ? source : listed))
                : insertByName(sources, source)
        );
    }

    applyRemoved(stamp: number, sourceId: number): void {
        if (this.isNewer(sourceId, stamp)) return;
        this.readStamps.set(sourceId, stamp);
        this.sourcesState.update((sources) => sources.filter((source) => source.id !== sourceId));
    }

    private isNewer(sourceId: number, stamp: number): boolean {
        return (this.readStamps.get(sourceId) ?? 0) > stamp;
    }
}

/** Where the server would list it: by name, ignoring case. */
function insertByName(sources: MarketSource[], added: MarketSource): MarketSource[] {
    const index = sources.findIndex((source) => compareByName(source, added) > 0);
    return index === -1 ? [...sources, added] : [...sources.slice(0, index), added, ...sources.slice(index)];
}

function compareByName(first: MarketSource, second: MarketSource): number {
    return first.name.toLowerCase().localeCompare(second.name.toLowerCase());
}
