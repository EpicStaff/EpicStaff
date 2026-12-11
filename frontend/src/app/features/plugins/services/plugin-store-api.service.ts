import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';
import { PluginStoreInstallRequest } from '../models/market.model';
import { PackageReview } from '../models/plugin-admin.model';
import {
    PluginStoreFacets,
    PluginStoreListing,
    PluginStoreOrganization,
    PluginStorePlugin,
    PluginStoreQuery,
} from '../models/plugin-store.model';
import { PluginSuspendPreview } from '../models/plugin-suspend-preview.model';

/**
 * The plugins the market sources list, as their last good sync stored them: browsed by anyone in the organization
 * (`/api/plugin-store/`), installed by a SuperAdmin (`/api/admin/plugin-store/install/`), and added to, removed from or
 * requested for the organization worked in (`/api/plugins/<identifier>/organization/…`).
 *
 * The organization calls name no organization and no grant: the active-organization interceptor sends the one worked
 * in, and the server finds the plugin's grant in it. Each answers 400 `org_context_required` without one, 403
 * `org_membership_required` for an organization the caller is not in, and 403 `permission_denied` when the caller may
 * not do it.
 */
@Injectable({ providedIn: 'root' })
export class PluginStoreApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** One page of the listings that match; an empty search or a `false` filter is left out. */
    list(query: PluginStoreQuery): Observable<ApiGetRequest<PluginStoreListing>> {
        let params = new HttpParams().set('page', String(query.page)).set('page_size', String(query.pageSize));
        if (query.q) params = params.set('q', query.q);
        if (query.source !== null) params = params.set('source', String(query.source));
        if (query.category !== null) params = params.set('category', query.category);
        if (query.installed) params = params.set('installed', 'true');
        if (query.inMyOrg) params = params.set('in_my_org', 'true');
        return this.http.get<ApiGetRequest<PluginStoreListing>>(this.storeUrl(), { params });
    }

    facets(): Observable<PluginStoreFacets> {
        return this.http.get<PluginStoreFacets>(`${this.storeUrl()}facets/`);
    }

    plugin(sourceId: number, identifier: string): Observable<PluginStorePlugin> {
        return this.http.get<PluginStorePlugin>(`${this.storeUrl()}${sourceId}/${encodeURIComponent(identifier)}/`);
    }

    /**
     * Downloads the release from its market and stores it as a pending package, as an upload does; answers with its
     * review. Nothing is installed until the review is approved. SuperAdmin.
     */
    install(request: PluginStoreInstallRequest): Observable<PackageReview> {
        return this.http.post<PackageReview>(`${this.configService.apiUrl}admin/plugin-store/install/`, request);
    }

    /**
     * Adds the plugin to the organization (needs "edit organization"). Refused with 404 `plugin_not_found`, 403
     * `permission_escalation_denied` (it declares access the caller's role lacks), 409 `plugin_not_running` or
     * `plugin_already_granted`. An inactive organization answers 403 `org_membership_required`, as for a non-member.
     */
    addToOrganization(identifier: string): Observable<PluginStoreOrganization> {
        return this.http.post<PluginStoreOrganization>(this.organizationUrl(identifier), {});
    }

    /**
     * Brings back a plugin removed from the organization. Refused with 404 `grant_not_found`, 403
     * `permission_escalation_denied`, 409 `grant_not_suspended`, `plugin_uninstalling` or
     * `grant_suspended_by_superadmin`
     * (only a SuperAdmin resumes what a SuperAdmin suspended).
     */
    resumeInOrganization(identifier: string): Observable<PluginStoreOrganization> {
        return this.http.post<PluginStoreOrganization>(`${this.organizationUrl(identifier)}resume/`, {});
    }

    /** What removing the plugin would stop in the organization. Refused with 404 `grant_not_found`. */
    organizationRemovalPreview(identifier: string): Observable<PluginSuspendPreview> {
        return this.http.get<PluginSuspendPreview>(`${this.organizationUrl(identifier)}removal-preview/`);
    }

    /**
     * Removes the plugin from the organization: suspended, its data kept until the grace period ends. Refused with 404
     * `grant_not_found`, 409 `grant_not_suspendable` or `plugin_uninstalling`.
     */
    removeFromOrganization(identifier: string): Observable<PluginStoreOrganization> {
        return this.http.post<PluginStoreOrganization>(`${this.organizationUrl(identifier)}remove/`, {});
    }

    /**
     * Emails the organization's admins asking them to add the plugin (anyone who cannot add it). Refused with 404
     * `plugin_not_found`, 409 `plugin_not_running`, `plugin_already_granted`, `plugin_request_not_needed` or
     * `plugin_request_no_recipient`, 429 `plugin_request_too_soon` (the wait per plugin, or the daily limit across
     * plugins; the server's message says which, and the error's `context.next_request_at` when the caller may ask
     * again), 503 `plugin_request_email_unavailable` and 502 `plugin_request_not_delivered` (nothing recorded).
     */
    requestPlugin(identifier: string): Observable<PluginStoreOrganization> {
        return this.http.post<PluginStoreOrganization>(`${this.organizationUrl(identifier)}requests/`, {});
    }

    private storeUrl(): string {
        return `${this.configService.apiUrl}plugin-store/`;
    }

    private organizationUrl(identifier: string): string {
        return `${this.configService.apiUrl}plugins/${encodeURIComponent(identifier)}/organization/`;
    }
}
