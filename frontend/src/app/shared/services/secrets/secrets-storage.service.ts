import { HttpErrorResponse } from '@angular/common/http';
import { computed, inject, Injectable, signal } from '@angular/core';
import { ActionCode, BinnedSecret, CreateSecretRequest, ResourceCode, Secret, SecretSelectItem } from '@shared/models';
import { canOnEntity } from '@shared/utils';
import { catchError, finalize, forkJoin, map, Observable, of, shareReplay, tap, throwError } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { StorageService } from '../app-storage.service';
import { SecretsApiService } from './secrets-api.service';

const TAIL_LENGTH = 4;
/** Why a selected secret is locked in a picker: read out with it, since a disabled option takes no tooltip. */
export const SECRET_NOT_USABLE = "You can't use this secret";

@Injectable({ providedIn: 'root' })
export class SecretsStorageService implements StorageService {
    private readonly secretsApiService = inject(SecretsApiService);
    private readonly permissions = inject(PermissionsService);

    private secretsSignal = signal<Secret[]>([]);
    public readonly secrets = this.secretsSignal.asReadonly();
    /** The secrets a new reference may name: referencing a secret needs Use on it. */
    public readonly usableSecrets = computed(() => this.secretsSignal().filter((secret) => this.isUsable(secret)));
    public secretsLoaded = signal<boolean>(false);
    private binnedSignal = signal<BinnedSecret[]>([]);
    /** Secrets in the recycle bin: a resource can still link to one until it's purged. */
    public readonly binnedSecrets = this.binnedSignal.asReadonly();
    // Every node-secrets-field and config dialog independently calls getSecrets() on their own
    // mount/build — without sharing the in-flight request, opening e.g. a CDT panel (pre + post
    // secrets fields mounting at once) fires one duplicate GET /secrets/ per concurrent caller
    // before the first response lands.
    private pendingRequest$: Observable<Secret[]> | null = null;
    // Only the latest request fills the lists: an older one still in flight may predate a change on the server.
    private latestRequestId = 0;

    getSecrets(forceRefresh = false): Observable<Secret[]> {
        if (this.secretsLoaded() && !forceRefresh) {
            return of(this.secretsSignal());
        }
        return this.pendingRequest$ ?? this.requestSecrets();
    }

    /**
     * Reloads the lists when they are loaded, e.g. after an import created secrets, and emits once the reload is
     * done. It starts at once, whether or not anyone subscribes, and does not join a request already in flight: that
     * one was sent before the change. The current lists stay until it lands, and stay as they are when it fails.
     * Nothing is loaded when nobody has loaded the lists yet: the first reader gets them fresh.
     */
    reloadIfLoaded(): Observable<void> {
        if (!this.secretsLoaded()) return of(undefined);
        const reload$ = this.requestSecrets().pipe(
            map(() => undefined),
            catchError(() => of(undefined)),
            shareReplay({ bufferSize: 1, refCount: false })
        );
        reload$.subscribe();
        return reload$;
    }

    createSecret(dto: CreateSecretRequest): Observable<Secret> {
        return this.secretsApiService.createSecret(dto).pipe(tap((secret) => this.createOrUpdateSecretInCache(secret)));
    }

    updateSecretValue(id: number, value: string): Observable<Secret> {
        return this.secretsApiService
            .updateSecretValue(id, value)
            .pipe(tap((secret) => this.createOrUpdateSecretInCache(secret)));
    }

    deleteSecret(id: number): Observable<void> {
        return this.secretsApiService.deleteSecret(id).pipe(tap(() => this.moveSecretToBin(id)));
    }

    /**
     * A secret picker's options: the live secrets the user may use (a new reference needs Use), plus each selected
     * secret that can't be picked again, so the field shows it instead of looking empty: a live one without Use is
     * locked, one in the recycle bin is named as binned (a new link to one is refused).
     */
    selectItems(selected: number | number[] | null | undefined): SecretSelectItem[] {
        const selectedIds = new Set(Array.isArray(selected) ? selected : selected == null ? [] : [selected]);
        const live = this.secretsSignal()
            .filter((secret) => this.isUsable(secret) || selectedIds.has(secret.id))
            .map((secret): SecretSelectItem => {
                const item = { name: secret.name, value: secret.id, tip: this.maskTail(secret.tail) };
                return this.isUsable(secret) ? item : { ...item, tip: SECRET_NOT_USABLE, icon: 'lock', disabled: true };
            });
        const binned = this.binnedSignal()
            .filter((secret) => selectedIds.has(secret.id))
            .map((secret) => ({ name: `${secret.name} (in the recycle bin)`, value: secret.id }));
        return [...live, ...binned];
    }

    /**
     * Whether the user may use this secret: a live one by its own actions; one in the recycle bin, whose actions
     * are not loaded, by the role; an unknown id never.
     */
    canUseSecret(id: number): boolean {
        const live = this.secretsSignal().find((secret) => secret.id === id);
        if (live) return this.isUsable(live);
        return this.isBinned(id) && this.permissions.can(ResourceCode.Secrets, ActionCode.Use);
    }

    isBinned(id: number): boolean {
        return this.binnedSignal().some((secret) => secret.id === id);
    }

    /**
     * `value` is write-only and never returned by the API — the backend only ever
     * gives us `tail` (SecretEncryption.encrypt, django_app/tables/services/secrets/encryption.py:
     * last 4 chars, or "" if the original was under 9 chars). So the preview can only
     * ever be a fixed mask plus that tail, never real leading characters.
     */
    maskTail(tail: string): string {
        if (tail.length < TAIL_LENGTH) {
            return '••••••••';
        }
        return `••••${tail}`;
    }

    namesForIds(ids: number[]): string[] {
        const selected = new Set(ids);
        return this.secretsSignal()
            .filter((secret) => selected.has(secret.id))
            .map((secret) => secret.name);
    }

    private isUsable(secret: Secret): boolean {
        return canOnEntity(secret, ActionCode.Use, this.permissions, ResourceCode.Secrets);
    }

    /** Fetches both lists as the new shared in-flight request; its answer fills the lists unless a newer one was sent. */
    private requestSecrets(): Observable<Secret[]> {
        const requestId = ++this.latestRequestId;
        const live$ = this.secretsApiService.getSecrets().pipe(
            // A member/viewer has no access to this endpoint at all — that's a permanent,
            // by-design restriction (see SKIP_FORBIDDEN_RELOAD on this request), not a
            // failure worth surfacing as an error toast to every secrets consumer.
            // Cache it as "loaded, zero secrets" instead of rethrowing.
            catchError((err: HttpErrorResponse) => (err.status === 403 ? of([]) : throwError(() => err)))
        );
        // Only names a binned secret a picker still holds: a failure must never break the live list.
        const binned$ = this.secretsApiService.getBinnedSecrets().pipe(catchError(() => of([])));
        const request$: Observable<Secret[]> = forkJoin([live$, binned$]).pipe(
            tap(([secrets, binned]) => {
                if (requestId !== this.latestRequestId) return;
                this.binnedSignal.set(binned);
                this.createSecretsInCache(secrets);
            }),
            map(([secrets]) => secrets),
            finalize(() => {
                if (this.pendingRequest$ === request$) this.pendingRequest$ = null;
            }),
            shareReplay({ bufferSize: 1, refCount: false })
        );
        this.pendingRequest$ = request$;
        return request$;
    }

    private createOrUpdateSecretInCache(updated: Secret): void {
        this.secretsSignal.update((secrets) => {
            const index = secrets.findIndex((s) => s.id === updated.id);
            if (index >= 0) {
                secrets[index] = updated;
            } else {
                secrets.push(updated);
            }
            return [...secrets];
        });
    }

    private createSecretsInCache(secrets: Secret[]): void {
        this.secretsSignal.set(secrets);
        this.secretsLoaded.set(true);
    }

    /** A deleted secret goes to the recycle bin: pickers that still hold it name it as binned. */
    private moveSecretToBin(id: number): void {
        const deleted = this.secretsSignal().find((secret) => secret.id === id);
        this.secretsSignal.set(this.secretsSignal().filter((secret) => secret.id !== id));
        if (deleted) {
            this.binnedSignal.update((binned) => [...binned, { id: deleted.id, name: deleted.name }]);
        }
    }

    clear(): void {
        this.secretsSignal.set([]);
        this.binnedSignal.set([]);
        this.secretsLoaded.set(false);
    }
}
