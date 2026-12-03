import { computed, inject, Injectable, Signal } from '@angular/core';
import {
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_NAIVE_SEARCH_LIMIT,
    DEFAULT_NAIVE_SIMILARITY_THRESHOLD,
} from '@shared/constants';
import { idInOrg, NewChunkSettings } from '@shared/models';
import { maxChunkOverlap } from '@shared/utils';

import { ActiveOrgService } from './auth/active-org.service';
import { UserPreferencesService } from './auth/user-preferences.service';

/** What a new naive RAG, its document configs and a new knowledge search start with, from the user's preferences. */
@Injectable({
    providedIn: 'root',
})
export class NewKnowledgeDefaultsService {
    private readonly preferencesService = inject(UserPreferencesService);
    private readonly activeOrgService = inject(ActiveOrgService);

    private readonly knowledge = this.preferencesService.section('knowledge');

    /**
     * The chunk settings to send when document configs are created. A size and an overlap that don't fit together
     * (the overlap must be at most half of the size) are both left out, so the server's defaults apply rather than the
     * server refusing to create the configs.
     */
    readonly chunkSettings: Signal<NewChunkSettings> = computed(() => {
        const { chunk_strategy, chunk_size, chunk_overlap } = this.knowledge();
        const settings: NewChunkSettings = {};
        if (chunk_strategy !== null) settings.chunk_strategy = chunk_strategy;
        if (this.fitsChunkSize(chunk_size, chunk_overlap)) {
            if (chunk_size !== null) settings.chunk_size = chunk_size;
            if (chunk_overlap !== null) settings.chunk_overlap = chunk_overlap;
        }
        return settings;
    });

    readonly searchLimit: Signal<number> = computed(() => this.knowledge().search_limit ?? DEFAULT_NAIVE_SEARCH_LIMIT);

    readonly similarityThreshold: Signal<number> = computed(
        () => this.knowledge().similarity_threshold ?? DEFAULT_NAIVE_SIMILARITY_THRESHOLD
    );

    /** The chunk size a stored one stands for: `null` takes the server's default. */
    chunkSizeInEffect(size: number | null): number {
        return size ?? DEFAULT_CHUNK_SIZE;
    }

    /** The chunk overlap a stored one stands for: `null` takes the server's default. */
    chunkOverlapInEffect(overlap: number | null): number {
        return overlap ?? DEFAULT_CHUNK_OVERLAP;
    }

    /** Whether a stored chunk size and overlap fit together: the overlap in effect is at most half of the size in effect. */
    fitsChunkSize(size: number | null, overlap: number | null): boolean {
        return this.chunkOverlapInEffect(overlap) <= maxChunkOverlap(this.chunkSizeInEffect(size));
    }

    /** The user's embedder for the active org while it is one of `availableIds`; else none. */
    embedderAmong(availableIds: readonly number[]): number | null {
        const mine = idInOrg(this.knowledge().embedder_id, this.activeOrgService.activeOrgId());
        return mine !== null && availableIds.includes(mine) ? mine : null;
    }
}
