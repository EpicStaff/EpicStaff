import { inject, Injectable } from '@angular/core';

import { ProfileService } from './auth/profile.service';

/** A list whose last chosen sort is remembered. */
export type RememberedSortList = 'flows' | 'tools' | 'venvs';

const KEY_PREFIX = 'list-sort';

/**
 * Remembers the sort the signed-in user last chose on a list, per user, in this browser. Without a signed-in user
 * nothing is read or written. Unreadable or blocked storage only costs the memory.
 */
@Injectable({
    providedIn: 'root',
})
export class ListSortMemoryService {
    private readonly profileService = inject(ProfileService);

    /** The sort last chosen on `list`, or `null` when none was stored or it is not one of `allowed`. */
    read<T extends string>(list: RememberedSortList, allowed: readonly T[]): T | null {
        const key = this.storageKey(list);
        if (key === null) return null;
        try {
            const stored = localStorage.getItem(key);
            return allowed.find((sort) => sort === stored) ?? null;
        } catch {
            return null;
        }
    }

    write(list: RememberedSortList, sort: string): void {
        const key = this.storageKey(list);
        if (key === null) return;
        try {
            localStorage.setItem(key, sort);
        } catch {
            // Full or blocked storage only costs the memory across reloads.
        }
    }

    private storageKey(list: RememberedSortList): string | null {
        const userId = this.profileService.currentUserSignal()?.id;
        return userId === undefined ? null : `${KEY_PREFIX}:${userId}:${list}`;
    }
}
