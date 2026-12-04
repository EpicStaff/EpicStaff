import { inject, Injectable, signal } from '@angular/core';
import {
    CreateOrganizationRequest,
    GetOrganizationResponse,
    OrganizationDeleteReport,
    UpdateOrganizationRequest,
} from '@shared/models';
import { StorageService } from '@shared/services';
import { catchError, map, Observable, of, tap, throwError } from 'rxjs';

import { AdminOrganizationsService, ListOrganizationsParams } from './organizations.service';

@Injectable({
    providedIn: 'root',
})
export class OrganizationsStorageService implements StorageService {
    private organizationsSignal = signal<GetOrganizationResponse[]>([]);
    private organizationsLoaded = signal<boolean>(false);
    /** The Organizations tab's search and status filter results, kept apart from the unfiltered cache. */
    private listedOrganizationsSignal = signal<GetOrganizationResponse[]>([]);
    public readonly organizations = this.organizationsSignal.asReadonly();
    public readonly isOrganizationsLoaded = this.organizationsLoaded.asReadonly();
    public readonly listedOrganizations = this.listedOrganizationsSignal.asReadonly();

    private readonly apiService = inject(AdminOrganizationsService);

    createOrganization(data: CreateOrganizationRequest): Observable<GetOrganizationResponse> {
        return this.apiService.createOrganization(data).pipe(
            tap((newOrg) => {
                this.organizationsSignal.update((orgs) => [...orgs, newOrg]);
            }),
            catchError((err) => throwError(() => err))
        );
    }

    /** The unfiltered organizations, from the cache unless `forceRefresh`. */
    getOrganizations(forceRefresh = false): Observable<GetOrganizationResponse[]> {
        if (this.organizationsLoaded() && !forceRefresh) {
            return of(this.organizationsSignal());
        }
        return this.apiService.list().pipe(
            map((response) => response.results),
            tap((organizations) => {
                this.organizationsSignal.set(organizations);
                this.organizationsLoaded.set(true);
            }),
            catchError((err) => {
                this.organizationsLoaded.set(false);
                return throwError(() => err);
            })
        );
    }

    /**
     * Loads `listedOrganizations` for `params`; the unfiltered cache is left as it is. Each subscription sends its own
     * request, and unsubscribing cancels it: a list request a newer one replaced must not overwrite the list when it
     * answers late.
     */
    listOrganizations(params: ListOrganizationsParams): Observable<GetOrganizationResponse[]> {
        return this.apiService.list(params).pipe(
            map((response) => response.results),
            tap((organizations) => this.listedOrganizationsSignal.set(organizations))
        );
    }

    updateOrganization(id: number, data: UpdateOrganizationRequest): Observable<GetOrganizationResponse> {
        return this.apiService.updateOrganization(id, data).pipe(
            tap((updated) => {
                this.updateOrganizationInCache(updated);
            }),
            catchError((err) => throwError(() => err))
        );
    }

    deactivateOrganization(id: number): Observable<void> {
        return this.apiService.deactivateOrganization(id).pipe(
            tap(() => {
                this.setActiveInCache(id, false);
            }),
            catchError((err) => throwError(() => err))
        );
    }

    reactivateOrganization(id: number): Observable<void> {
        return this.apiService.reactivateOrganization(id).pipe(
            tap(() => {
                this.setActiveInCache(id, true);
            }),
            catchError((err) => throwError(() => err))
        );
    }

    deleteOrganization(id: number, dryRun: boolean, verificationPhrase?: string): Observable<OrganizationDeleteReport> {
        return this.apiService.deleteOrganization(id, dryRun, verificationPhrase).pipe(
            tap(() => {
                if (!dryRun) {
                    this.removeFromCache(id);
                }
            }),
            catchError((err) => throwError(() => err))
        );
    }

    clear(): void {
        this.organizationsSignal.set([]);
        this.organizationsLoaded.set(false);
        this.listedOrganizationsSignal.set([]);
    }

    /** An organization missing from the filtered list is not added: it may not match the filter. */
    private updateOrganizationInCache(updated: GetOrganizationResponse): void {
        const replace = (orgs: GetOrganizationResponse[]) =>
            orgs.map((organization) => (organization.id === updated.id ? updated : organization));
        this.organizationsSignal.update((orgs) =>
            orgs.some((organization) => organization.id === updated.id) ? replace(orgs) : [...orgs, updated]
        );
        this.listedOrganizationsSignal.update(replace);
    }

    private removeFromCache(id: number): void {
        this.updateBothLists((orgs) => orgs.filter((organization) => organization.id !== id));
    }

    private setActiveInCache(id: number, isActive: boolean): void {
        this.updateBothLists((orgs) =>
            orgs.map((organization) =>
                organization.id === id ? { ...organization, is_active: isActive } : organization
            )
        );
    }

    private updateBothLists(change: (orgs: GetOrganizationResponse[]) => GetOrganizationResponse[]): void {
        this.organizationsSignal.update(change);
        this.listedOrganizationsSignal.update(change);
    }
}
