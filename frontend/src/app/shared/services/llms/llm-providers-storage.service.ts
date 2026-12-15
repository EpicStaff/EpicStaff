import { inject, Injectable, signal } from '@angular/core';
import { LLMProvider, ProviderModelType } from '@shared/models';
import { catchError, finalize, Observable, of, shareReplay, tap, throwError } from 'rxjs';

import { StorageService } from '../app-storage.service';
import { LLMProvidersService } from './llm-providers.service';

@Injectable({
    providedIn: 'root',
})
export class LlmProvidersStorageService implements StorageService {
    private readonly llmProvidersService = inject(LLMProvidersService);

    // All providers (unfiltered)
    private providersSignal = signal<LLMProvider[]>([]);
    private providersLoaded = signal<boolean>(false);

    public readonly providers = this.providersSignal.asReadonly();
    public readonly isProvidersLoaded = this.providersLoaded.asReadonly();

    // Per-type cache
    private providersByTypeSignal = signal<Map<ProviderModelType, LLMProvider[]>>(new Map());
    private providerTypesLoaded = signal<Set<ProviderModelType>>(new Set());
    // Shared in-flight request per type so concurrent callers reuse one HTTP.
    private readonly providerTypeRequests = new Map<ProviderModelType, Observable<LLMProvider[]>>();

    public readonly providersByType = this.providersByTypeSignal.asReadonly();

    getProviders(forceRefresh = false): Observable<LLMProvider[]> {
        if (this.providersLoaded() && !forceRefresh) {
            return of(this.providersSignal());
        }
        return this.llmProvidersService.getProviders().pipe(
            tap((providers) => {
                this.providersSignal.set(providers);
                this.providersLoaded.set(true);
            }),
            catchError((err) => {
                this.providersLoaded.set(false);
                return throwError(() => err);
            })
        );
    }

    clear(): void {
        this.providersSignal.set([]);
        this.providersLoaded.set(false);
        this.providersByTypeSignal.set(new Map());
        this.providerTypesLoaded.set(new Set());
    }

    getProvidersByType(type: ProviderModelType, forceRefresh = false): Observable<LLMProvider[]> {
        if (this.providerTypesLoaded().has(type) && !forceRefresh) {
            return of(this.providersByTypeSignal().get(type) ?? []);
        }

        const inFlight = this.providerTypeRequests.get(type);
        if (inFlight && !forceRefresh) {
            return inFlight;
        }

        const request$ = this.llmProvidersService.getProvidersByQuery(type).pipe(
            tap((providers) => {
                this.providersByTypeSignal.update((map) => {
                    const updated = new Map(map);
                    updated.set(type, providers);
                    return updated;
                });
                this.providerTypesLoaded.update((set) => {
                    const updated = new Set(set);
                    updated.add(type);
                    return updated;
                });
            }),
            catchError((err) => {
                this.providerTypesLoaded.update((set) => {
                    const updated = new Set(set);
                    updated.delete(type);
                    return updated;
                });
                return throwError(() => err);
            }),
            finalize(() => this.providerTypeRequests.delete(type)),
            shareReplay(1)
        );
        this.providerTypeRequests.set(type, request$);
        return request$;
    }
}
