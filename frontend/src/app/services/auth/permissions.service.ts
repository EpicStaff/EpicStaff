import { HttpClient, HttpContext } from '@angular/common/http';
import { inject, Injectable, signal } from '@angular/core';
import {
    ActionCode,
    ActivePermissions,
    CatalogResponse,
    MyOrgPermissionsResponse,
    OrgCapability,
    ResourceCode,
} from '@shared/models';
import { StorageService } from '@shared/services';
import { Observable, of, tap } from 'rxjs';

import { ConfigService } from '../config';

/** Met when the user may do any one of these actions on the resource. */
export interface PermissionRequirement {
    readonly resource: ResourceCode;
    readonly anyOf: readonly ActionCode[];
}

@Injectable({
    providedIn: 'root',
})
export class PermissionsService implements StorageService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    private get baseUrl(): string {
        return `${this.configService.apiUrl}permissions/`;
    }

    private readonly _active = signal<ActivePermissions | null>(null);
    readonly active = this._active.asReadonly();

    /** `null` is a legitimate loaded value for `_active` (a user with zero memberships), so
     *  "loaded" is tracked separately to tell it apart from "never loaded / cleared". */
    private readonly _isActivePermissionsLoaded = signal(false);

    private readonly _isSuperadmin = signal(false);

    private readonly _catalog = signal<CatalogResponse | null>(null);
    readonly catalog = this._catalog.asReadonly();

    /** Cross-org capabilities from `GET /api/permissions/me/orgs/`. */
    private readonly _orgCaps = signal<MyOrgPermissionsResponse | null>(null);
    readonly orgCaps = this._orgCaps.asReadonly();

    setActivePermissions(p: ActivePermissions | null): void {
        this._active.set(p);
        this._isActivePermissionsLoaded.set(true);
    }

    /** Whether the active-org permission set is known (loaded, possibly as `null`), as opposed to
     *  never loaded or cleared. While false, a `false` from `can()` means "unknown", not "denied". */
    isActivePermissionsLoaded(): boolean {
        return this._isActivePermissionsLoaded();
    }

    /** Whether the cross-org capabilities from `/me/orgs/` are known. While false, a `false` from
     *  `canInAnyOrg()` means "unknown", not "denied". */
    isOrgPermissionsLoaded(): boolean {
        return this._orgCaps() !== null;
    }

    setSuperadmin(value: boolean): void {
        this._isSuperadmin.set(value);
    }

    can(resource: ResourceCode, action: ActionCode): boolean {
        if (this._isSuperadmin()) return true;

        const p = this._active();
        if (p === null) return false;
        if (p.permissions === '*') return true;
        const actions = p.permissions[resource];
        return Array.isArray(actions) && actions.includes(action);
    }

    canAny(resource: ResourceCode, actions: readonly ActionCode[]): boolean {
        return actions.some((action) => this.can(resource, action));
    }

    meets(requirement: PermissionRequirement): boolean {
        return this.canAny(requirement.resource, requirement.anyOf);
    }

    /** Multi-org gate: can the current user do `action` on `resource` in org `orgId`?
     *  Backed by `/me/orgs/` capabilities. Superadmin short-circuits to true. */
    canInOrg(orgId: number, resource: ResourceCode, action: ActionCode): boolean {
        if (this._isSuperadmin()) return true;
        const caps = this._orgCaps();
        const org = caps?.orgs?.find((o) => o.org.id === orgId);
        return !!org && (org.permissions[resource]?.includes(action) ?? false);
    }

    /** Cross-org gate: does the caller have `action` on `resource` in AT LEAST ONE org?
     *  Backed by `/me/orgs/` — independent of the active-org selector.
     *  Use this for cross-org pages like the workspace admin panel. */
    canInAnyOrg(resource: ResourceCode, action: ActionCode): boolean {
        if (this._isSuperadmin()) return true;
        const caps = this._orgCaps();
        return !!caps?.orgs?.some((o) => o.permissions[resource]?.includes(action) ?? false);
    }

    /** Orgs where the current user can perform `action` on `resource`.
     *  Returns `[]` for superadmins — callers should fall back to the full org list. */
    orgsWith(resource: ResourceCode, action: ActionCode): { id: number; name: string }[] {
        if (this._isSuperadmin()) return [];
        const caps = this._orgCaps();
        return (
            caps?.orgs
                ?.filter((o: OrgCapability) => o.permissions[resource]?.includes(action) ?? false)
                .map((o) => o.org) ?? []
        );
    }

    isPlatformAction(resource: ResourceCode, action: ActionCode): boolean {
        const catalog = this._catalog();
        if (!catalog) return false;
        const resType = catalog.resource_types.find((r) => r.code === resource);
        return !!resType && (resType.platform_actions ?? []).includes(action);
    }

    canEditSecrets(subjectResource: ResourceCode): boolean {
        return (
            this.can(subjectResource, ActionCode.Read) &&
            this.can(subjectResource, ActionCode.Update) &&
            this.can(ResourceCode.Secrets, ActionCode.Use)
        );
    }

    /** Entering a secret's value needs Read, to find the secret in the Secrets list, and Update, to replace the value. */
    canEnterSecretValues(): boolean {
        return this.can(ResourceCode.Secrets, ActionCode.Read) && this.can(ResourceCode.Secrets, ActionCode.Update);
    }

    /** Whether any Settings tab is open to the caller in the active org. */
    canOpenConfigureModelsDialog(): boolean {
        return (
            this.can(ResourceCode.LlmConfigs, ActionCode.Read) ||
            this.canSeeVoiceSettings() ||
            this.can(ResourceCode.Webhooks, ActionCode.Read) ||
            this.canAny(ResourceCode.Secrets, [ActionCode.Read, ActionCode.Create]) ||
            this.canSeePluginActivity()
        );
    }

    /** Plugin activity is audit data: whoever may read the org's audit trail sees what plugins do in it. */
    canSeePluginActivity(): boolean {
        return this.configService.isPluginsEnabled && this.can(ResourceCode.Audit, ActionCode.Read);
    }

    /** The Voice / Twilio settings exist only while voice is on (`REALTIME_ENABLED`); then they need Read on Voice. */
    canSeeVoiceSettings(): boolean {
        return this.configService.isRealtimeEnabled && this.can(ResourceCode.Voice, ActionCode.Read);
    }

    /** Quickstart creates LLM configs and then updates the defaults, so it needs both. */
    canApplyQuickstart(): boolean {
        return (
            this.can(ResourceCode.LlmConfigs, ActionCode.Create) && this.can(ResourceCode.LlmConfigs, ActionCode.Update)
        );
    }

    get isSuperadmin(): boolean {
        return this._isSuperadmin();
    }

    get roleName(): string | null {
        return this._active()?.role?.name ?? null;
    }

    /** Fetches and caches the static permissions catalog. Safe to call multiple times. */
    loadCatalog(): Observable<CatalogResponse> {
        const cached = this._catalog();
        if (cached) return of(cached);
        return this.http
            .get<CatalogResponse>(`${this.baseUrl}catalog/`)
            .pipe(tap((catalog) => this._catalog.set(catalog)));
    }

    /** Fetches the current user's permissions for the active org.
     *  Requires X-Organization-Id header (attached automatically by the interceptor). */
    loadActivePermissions(): Observable<ActivePermissions> {
        return this.fetchActivePermissions(new HttpContext()).pipe(
            tap((permissions) => this.applyActivePermissions(permissions))
        );
    }

    /** Fetches the current user's cross-org capabilities.
     *  Does NOT use the X-Organization-Id header (excluded in the interceptor). */
    loadOrgPermissions(): Observable<MyOrgPermissionsResponse> {
        return this.fetchOrgPermissions(new HttpContext()).pipe(tap((res) => this.applyOrgPermissions(res)));
    }

    /** `GET /me/` without keeping the result: for a caller that applies it only once everything it needs arrived. */
    fetchActivePermissions(context: HttpContext): Observable<ActivePermissions> {
        return this.http.get<ActivePermissions>(`${this.baseUrl}me/`, { context });
    }

    /** `GET /me/orgs/` without keeping the result: for a caller that applies it only once everything it needs arrived. */
    fetchOrgPermissions(context: HttpContext): Observable<MyOrgPermissionsResponse> {
        return this.http.get<MyOrgPermissionsResponse>(`${this.baseUrl}me/orgs/`, { context });
    }

    applyActivePermissions(permissions: ActivePermissions): void {
        this.setActivePermissions(permissions);
        this.setSuperadmin(permissions.is_superadmin);
    }

    applyOrgPermissions(orgPermissions: MyOrgPermissionsResponse): void {
        this._orgCaps.set(orgPermissions);
        this.setSuperadmin(orgPermissions.is_superadmin);
    }

    /** Whether the caller can access the workspace admin panel at all.
     *  True iff superadmin, or has read on Organizations/Users/Roles/Secrets in any org. */
    canAccessWorkspace(): boolean {
        return this.resolveDefaultWorkspaceTab() !== null;
    }

    canOpenDashboard(): boolean {
        return this.configService.isDashboardEnabled && this.can(ResourceCode.Dashboard, ActionCode.Read);
    }

    /** First workspace tab route the caller can access, or `null` if none.
     *  Superadmin → `/workspace/main`. Ordered: organizations → users → roles → api-keys. */
    resolveDefaultWorkspaceTab(): string | null {
        if (this._isSuperadmin()) return '/workspace/main';
        if (this.canInAnyOrg(ResourceCode.Organizations, ActionCode.Read)) return '/workspace/organizations';
        if (this.canInAnyOrg(ResourceCode.Memberships, ActionCode.Read)) return '/workspace/users';
        if (this.canInAnyOrg(ResourceCode.Roles, ActionCode.Read)) return '/workspace/roles';
        if (this.canInAnyOrg(ResourceCode.ApiKeys, ActionCode.Read)) return '/workspace/api-keys';
        return null;
    }

    resolveDefaultRoute(): string {
        const active = this._active();
        if (this._isSuperadmin()) return '/workspace/main';
        if (active === null) return '/unassigned';

        // The tools are on the Agents page, which shows only them without Agents:Read.
        if (this.can(ResourceCode.Agents, ActionCode.Read)) return '/agents';
        if (this.can(ResourceCode.Tools, ActionCode.Read)) return '/agents';
        if (this.can(ResourceCode.Flows, ActionCode.Read)) return '/flows/my';
        const storageTab = this.resolveStorageTab();
        if (storageTab) return storageTab;

        return '/profile';
    }

    /** First `/storage/*` tab the caller can read in the active org, or `null` if none.
     *  Ordered like the tabs: files → knowledge-sources → key-value-tables. */
    resolveStorageTab(): string | null {
        if (this.can(ResourceCode.Files, ActionCode.Read)) return '/storage/files';
        if (this.can(ResourceCode.KnowledgeSources, ActionCode.Read)) return '/storage/knowledge-sources';
        if (this.can(ResourceCode.KeyValueTables, ActionCode.Read)) return '/storage/key-value-tables';
        return null;
    }

    clear(): void {
        this._active.set(null);
        this._isActivePermissionsLoaded.set(false);
        this._isSuperadmin.set(false);
        this._catalog.set(null);
        this._orgCaps.set(null);
    }
}
