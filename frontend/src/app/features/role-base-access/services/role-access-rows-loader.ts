import { inject, Injectable, signal } from '@angular/core';
import { OwnRuleSummary, ResourceCode, RoleFileEntityPermissionRow } from '@shared/models';
import {
    catchError,
    EMPTY,
    expand,
    forkJoin,
    map,
    Observable,
    of,
    shareReplay,
    Subject,
    takeLast,
    takeUntil,
    tap,
} from 'rxjs';

import { FLAT_ENTITY_KINDS_OF_RESOURCE, FlatEntityKind } from '../utils/role-access.util';
import {
    EntityRowsPage,
    FileRowsResponse,
    RoleEntityPermissionsApiService,
} from './admin/role-entity-permissions-api.service';
import { RoleAccessDraft } from './role-access-draft';

/** Where the role editor's items come from: a saved role, with the organization a built-in role is listed in (null
 *  for a custom role); or, for a role being created, only the organization, whose items hold nothing yet. */
export type RoleAccessRowsSource = { roleId: number; orgId: number | null } | { orgId: number };

const PAGE_SIZE = 50;
/** The backend maximum: loading every item of a kind goes in pages this big. */
const EVERY_PAGE_SIZE = 200;
const ROOT_PATH = '';

/** What the backend answers for a role without a rule on any item. */
const NO_OWN_RULES: OwnRuleSummary = {
    rules: 0,
    rules_with_action: {},
    rules_without_action: {},
    has_items_without_rule: true,
};

/**
 * The one way rows reach `RoleAccessDraft`: every page, folder and search the role editor loads goes through here, and
 * each response's rows and summary are written into the draft before the caller sees it. The first page of every kind
 * (files: the root folder) is requested once per role and shared by the dialog's opening load and the view that shows
 * it, until its type is expanded (`refreshFirstPage`). A response that lands after another role or organization was
 * opened is not written. Provided next to the draft, by the role dialog. The views keep only what they show and in
 * which order.
 */
@Injectable()
export class RoleAccessRowsLoader {
    private readonly api = inject(RoleEntityPermissionsApiService);
    private readonly draft = inject(RoleAccessDraft);
    private readonly currentSource = signal<RoleAccessRowsSource | null>(null);
    private firstEntityPages = new Map<FlatEntityKind, Observable<EntityRowsPage>>();
    private rootFolder: Observable<FileRowsResponse> | null = null;
    /** Emits when another role or organization is opened: the loads of every page stop then. */
    private readonly sourceChanges = new Subject<void>();

    /** Where the views' items come from; null while no organization is chosen for a role being created. */
    readonly source = this.currentSource.asReadonly();

    /**
     * Starts on a role or an organization, after `draft.load` (or `draft.clearItems`): loads the first page of every
     * kind and the files root into the draft. Completes when each of them has answered or failed; a kind that failed
     * stays unknown to the draft (its top cells show "some" until a top click makes an action known) and is asked
     * again by the view that shows it, which shows the failure. Until it completes the draft holds the top states shown
     * before (`holdTopStates`). Null: no organization is chosen for a role being created, which has no rule on any
     * item, so nothing is loaded.
     */
    openRole(source: RoleAccessRowsSource | null): Observable<void> {
        this.sourceChanges.next();
        this.currentSource.set(source);
        this.firstEntityPages = new Map();
        this.rootFolder = null;
        this.draft.holdTopStates();
        if (!source) {
            for (const kind of [...FLAT_ENTITY_KINDS_OF_RESOURCE.values()].flat()) {
                this.draft.setOwnRuleSummary(kind, NO_OWN_RULES);
            }
            this.draft.setOwnRuleSummary('file', NO_OWN_RULES);
            this.draft.releaseTopStates();
            return of(undefined);
        }
        const firstLoads: Observable<unknown>[] = [
            ...[...FLAT_ENTITY_KINDS_OF_RESOURCE.values()].flat().map((kind) => this.loadEntityPage(kind, 1, '')),
            this.loadFolder(ROOT_PATH),
        ];
        return forkJoin(firstLoads.map((load) => load.pipe(catchError(() => of(null))))).pipe(
            map(() => undefined),
            // On completion only: an opening replaced by another leaves the held top states to that one.
            tap({
                complete: () => {
                    if (this.currentSource() === source) this.draft.releaseTopStates();
                },
            })
        );
    }

    /** One page of the items of a kind, found by the search when it is not empty. */
    loadEntityPage(kind: FlatEntityKind, page: number, search: string): Observable<EntityRowsPage> {
        const source = this.currentSource();
        if (page !== 1 || search) return this.requestEntityPage(source, kind, page, PAGE_SIZE, search);
        let firstPage = this.firstEntityPages.get(kind);
        if (!firstPage) {
            firstPage = this.shared(this.requestEntityPage(source, kind, 1, PAGE_SIZE, ''));
            this.firstEntityPages.set(kind, firstPage);
        }
        return firstPage;
    }

    /**
     * Called when a type is expanded: the next load of its first page (files: the root folder) asks the server again,
     * so an item created or deleted since shows as it is. The draft keeps every item edit by id.
     */
    refreshFirstPage(resourceCode: string): void {
        const kinds = FLAT_ENTITY_KINDS_OF_RESOURCE.get(resourceCode);
        if (kinds) for (const kind of kinds) this.firstEntityPages.delete(kind);
        else if (resourceCode === ResourceCode.Files) this.rootFolder = null;
    }

    /**
     * Every item of the kind, page after page, without a search, every page from the role or organization open now.
     * Completes once the last page is in; completes without a value, its request cancelled, when another role or
     * organization is opened first.
     */
    loadEveryEntityPage(kind: FlatEntityKind): Observable<void> {
        const source = this.currentSource();
        const requestPage = (page: number): Observable<EntityRowsPage> =>
            this.requestEntityPage(source, kind, page, EVERY_PAGE_SIZE, '');
        return requestPage(1).pipe(
            map((response) => ({ response, page: 1 })),
            expand(({ response, page }) =>
                response.next ? requestPage(page + 1).pipe(map((next) => ({ response: next, page: page + 1 }))) : EMPTY
            ),
            takeLast(1),
            map(() => undefined),
            takeUntil(this.sourceChanges)
        );
    }

    /** The items directly in one folder (`""` is the root). */
    loadFolder(folderPath: string): Observable<RoleFileEntityPermissionRow[]> {
        if (folderPath !== ROOT_PATH)
            return this.requestFiles({ parentPath: folderPath }).pipe(map(({ results }) => results));
        this.rootFolder ??= this.shared(this.requestFiles({ parentPath: ROOT_PATH }));
        return this.rootFolder.pipe(map(({ results }) => results));
    }

    /** The first matches of a search over the whole tree, with every folder above them. */
    searchFiles(term: string): Observable<FileRowsResponse> {
        return this.requestFiles({ search: term });
    }

    /** A first page without a search and without a next page lists every item of the kind: it replaces the kind's
     *  rows, so an item deleted since it was loaded leaves the draft. */
    private requestEntityPage(
        source: RoleAccessRowsSource | null,
        kind: FlatEntityKind,
        page: number,
        pageSize: number,
        search: string
    ): Observable<EntityRowsPage> {
        if (!source) return EMPTY;
        return this.api
            .listEntities(roleIdOf(source), kind, {
                page,
                pageSize,
                search: search || undefined,
                orgId: source.orgId ?? undefined,
            })
            .pipe(
                tap((response) => {
                    if (this.currentSource() !== source) return;
                    if (page === 1 && !search && !response.next) this.draft.replaceRows(kind, response.results);
                    else this.draft.addRows(kind, response.results);
                    // Only the first page carries the summary; a later page never clears it.
                    if (response.own_rule_summary) this.draft.setOwnRuleSummary(kind, response.own_rule_summary);
                })
            );
    }

    private requestFiles(query: { parentPath: string } | { search: string }): Observable<FileRowsResponse> {
        const source = this.currentSource();
        if (!source) return EMPTY;
        return this.api.listFiles(roleIdOf(source), query, source.orgId ?? undefined).pipe(
            tap((response) => {
                if (this.currentSource() !== source) return;
                this.draft.addRows('file', response.results);
                this.draft.setOwnRuleSummary('file', response.own_rule_summary);
            })
        );
    }

    /** One request for every subscriber; after a failure the next subscriber asks again. */
    private shared<Response>(request: Observable<Response>): Observable<Response> {
        return request.pipe(shareReplay({ bufferSize: 1, refCount: false }));
    }
}

/** Null for a role being created: its items are listed without a role. */
function roleIdOf(source: RoleAccessRowsSource): number | null {
    return 'roleId' in source ? source.roleId : null;
}
