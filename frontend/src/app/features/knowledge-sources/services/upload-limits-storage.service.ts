import { computed, DestroyRef, inject, Injectable, Signal, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { StorageService } from '@shared/services';
import { catchError, of, Subscription } from 'rxjs';

import { StorageUploadLimits } from '../../files/models/storage.models';
import { StorageApiService } from '../../files/services/storage-api.service';
import { describeKnowledgeUploadLimit, usableUploadLimits } from '../../files/utils/upload-limits.utils';

/**
 * Holds the server upload limits for the knowledge-sources feature, so every consumer in the
 * feature shares one HTTP call. Fetches lazily on the first read of any exposed signal — the
 * app bootstrap and screens that never show knowledge upload UI do not hit the endpoint.
 */
@Injectable({ providedIn: 'root' })
export class UploadLimitsStorageService implements StorageService {
    private readonly storageApi = inject(StorageApiService);
    private readonly destroyRef = inject(DestroyRef);

    private readonly loadedSignal = signal(false);
    private readonly limitsSignal = signal<StorageUploadLimits | null>(null);
    private subscription: Subscription | null = null;

    /** Raw server upload caps; null until loaded (or when the request failed). */
    readonly uploadLimits: Signal<StorageUploadLimits | null> = computed(() => {
        untracked(() => this.ensureLoaded());
        return this.limitsSignal();
    });

    /**
     * Knowledge-document file-size cap in bytes; null until loaded or when no usable cap is
     * configured. Consumers that want to distinguish those two cases read `hasLoaded`.
     */
    readonly maxKnowledgeFileBytes: Signal<number | null> = computed(
        () => usableUploadLimits(this.uploadLimits())?.max_knowledge_file_size ?? null
    );

    /** One-line size-cap hint for the upload UI; null when the limits are unknown. */
    readonly knowledgeUploadLimitHint: Signal<string | null> = computed(() =>
        describeKnowledgeUploadLimit(this.uploadLimits())
    );

    /** True once the response (or its catchError fallback) has resolved. */
    readonly hasLoaded: Signal<boolean> = computed(() => {
        untracked(() => this.ensureLoaded());
        return this.loadedSignal();
    });

    clear(): void {
        this.subscription?.unsubscribe();
        this.subscription = null;
        this.loadedSignal.set(false);
        this.limitsSignal.set(null);
    }

    private ensureLoaded(): void {
        if (this.subscription) return;
        this.subscription = this.storageApi
            .getUploadLimits()
            .pipe(
                catchError(() => of(null)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((limits) => {
                this.limitsSignal.set(limits);
                this.loadedSignal.set(true);
            });
    }
}
