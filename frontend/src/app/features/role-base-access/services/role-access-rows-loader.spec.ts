import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import {
    ActionCode,
    OwnRuleSummary,
    ResourceCode,
    RoleEntityPermissionRow,
    RoleFileEntityPermissionRow,
} from '@shared/models';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';
import { RoleAccessDraft, RoleAccessDraftResource } from './role-access-draft';
import { RoleAccessRowsLoader } from './role-access-rows-loader';

const { Read, Update } = ActionCode;

const ITEMS_URL = 'http://api/admin/roles/7/entity-permissions/';
const FILES_URL = `${ITEMS_URL}files/`;
/** The items of an organization for a role not created yet: the same rows, without a role. */
const ORGANIZATION_ITEMS_URL = 'http://api/admin/roles/entity-permissions/';
const ORGANIZATION_FILES_URL = `${ORGANIZATION_ITEMS_URL}files/`;
const FLAT_KINDS = ['flow', 'agent', 'python_tool', 'mcp_tool', 'knowledge_source', 'secret'];

const RESOURCES: readonly RoleAccessDraftResource[] = [
    { code: ResourceCode.Flows, kinds: ['flow'], entityActions: [Read, Update] },
    { code: ResourceCode.Files, kinds: ['file'], entityActions: [Read, Update] },
];

const NO_RULES: OwnRuleSummary = {
    rules: 0,
    rules_with_action: {},
    rules_without_action: {},
    has_items_without_rule: true,
};

/** Payroll, on a page not loaded, has its own rule: View and Edit. */
const ONE_FLOW_RULE: OwnRuleSummary = {
    rules: 1,
    rules_with_action: { [Read]: 1, [Update]: 1 },
    rules_without_action: {},
    has_items_without_rule: true,
};

function flow(entityId: number, name: string): RoleEntityPermissionRow {
    return { entity_id: entityId, name, actions: [Read], source: 'default_actions', editable_actions: [Read, Update] };
}

function file(entityId: number, path: string): RoleFileEntityPermissionRow {
    return {
        entity_id: entityId,
        name: path.replace(/\/$/, '').split('/').pop() ?? path,
        path,
        item_type: path.endsWith('/') ? 'folder' : 'file',
        actions: [Read],
        source: 'default_actions',
        editable_actions: [Read, Update],
        inherited_from: null,
        items_inside_differ: false,
        own_rules_inside: 0,
    };
}

function entityPage(results: RoleEntityPermissionRow[], summary: OwnRuleSummary | null, next: string | null = null) {
    return { count: results.length, next, previous: null, results, own_rule_summary: summary };
}

function fileRows(results: RoleFileEntityPermissionRow[]) {
    return { results, own_rule_summary: NO_RULES, more_matches: false };
}

describe('RoleAccessRowsLoader', () => {
    let http: HttpTestingController;
    let draft: RoleAccessDraft;
    let loader: RoleAccessRowsLoader;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
                RoleAccessDraft,
                RoleAccessRowsLoader,
            ],
        });
        http = TestBed.inject(HttpTestingController);
        draft = TestBed.inject(RoleAccessDraft);
        loader = TestBed.inject(RoleAccessRowsLoader);
        draft.load(RESOURCES, [{ resource_type: ResourceCode.Flows, actions: [Read] }]);
    });

    afterEach(() => http.verify());

    /** The query a request sent. */
    function params(request: TestRequest): Record<string, string | null> {
        return Object.fromEntries(request.request.params.keys().map((key) => [key, request.request.params.get(key)]));
    }

    function expectEntityCall(kind: string): TestRequest {
        return http.expectOne(
            (candidate) => candidate.url === ITEMS_URL && candidate.params.get('entity_kind') === kind
        );
    }

    /** Answers an opening load of an organization's items for a role being created: Billing among the flows, the
     *  folder hr at the root, nothing else; an existing item gets nothing from a role not created yet. */
    function answerOrganizationOpening(requests: TestRequest[]): void {
        for (const request of requests) {
            if (request.request.url === ORGANIZATION_FILES_URL)
                request.flush(fileRows([{ ...file(10, 'hr/'), actions: [] }]));
            else if (request.request.params.get('entity_kind') === 'flow')
                request.flush(entityPage([{ ...flow(1, 'Billing'), actions: [] }], NO_RULES));
            else request.flush(entityPage([], NO_RULES));
        }
    }

    /** Opens role 7 and answers its opening load: Billing on the first page of flows, the folder hr at the root. */
    function openRole(flows: { error?: boolean } = {}): { completed: boolean } {
        const state = { completed: false };
        loader.openRole({ roleId: 7, orgId: 3 }).subscribe({ complete: () => (state.completed = true) });
        for (const kind of FLAT_KINDS) {
            const request = expectEntityCall(kind);
            expect(params(request)).toEqual({ entity_kind: kind, page: '1', page_size: '50', org_id: '3' });
            if (kind !== 'flow') request.flush(entityPage([], NO_RULES));
            else if (flows.error) request.flush('boom', { status: 500, statusText: 'Server Error' });
            else request.flush(entityPage([flow(1, 'Billing')], ONE_FLOW_RULE, `${ITEMS_URL}?page=2`));
        }
        const root = http.expectOne((candidate) => candidate.url === FILES_URL);
        expect(params(root)).toEqual({ parent_path: '', org_id: '3' });
        root.flush(fileRows([file(10, 'hr/')]));
        return state;
    }

    it('loads the first page of every kind and the files root into the draft once, shared with the view that shows it', () => {
        const opening = openRole();

        expect(opening.completed).toBe(true);
        expect([draft.itemName('flow', 1), draft.itemName('file', 10)]).toEqual(['Billing', 'hr']);
        expect(draft.hasOwnRules('flow')).toBe(true);

        const shown: string[] = [];
        loader.loadEntityPage('flow', 1, '').subscribe((page) => shown.push(...page.results.map((row) => row.name)));
        loader.loadFolder('').subscribe((rows) => shown.push(...rows.map((row) => row.name)));

        // No second request: http.verify() in afterEach.
        expect(shown).toEqual(['Billing', 'hr']);
    });

    it('finishes the opening load when a kind fails, leaves that kind unknown, and asks again for the view', () => {
        const opening = openRole({ error: true });

        expect(opening.completed).toBe(true);
        // Unknown, not empty: the Default Actions hold View, the items may not.
        expect(draft.topState(ResourceCode.Flows, Read)).toBe('some');

        loader.loadEntityPage('flow', 1, '').subscribe();
        expectEntityCall('flow').flush(entityPage([flow(1, 'Billing')], NO_RULES));

        expect(draft.topState(ResourceCode.Flows, Read)).toBe('all');
    });

    it('requests nothing while no organization is chosen for a new role, and knows that no item of any kind has a rule', () => {
        loader.openRole(null).subscribe();

        expect(loader.source()).toBeNull();
        // Saved Default Actions hold no Edit, and no item can: "none", not the "some" of an unknown kind.
        expect(draft.topState(ResourceCode.Flows, Update)).toBe('none');
        expect(draft.topState(ResourceCode.Files, Read)).toBe('none');
    });

    it("loads the chosen organization's items, without a role, for a role being created", () => {
        let completed = false;
        loader.openRole({ orgId: 3 }).subscribe({ complete: () => (completed = true) });
        // Every request is taken at once, so a wrong one fails here and leaves none open.
        const opening = http.match(() => true);
        expect(opening.map((request) => ({ url: request.request.url, ...params(request) }))).toEqual(
            expect.arrayContaining([
                ...FLAT_KINDS.map((kind) => ({
                    url: ORGANIZATION_ITEMS_URL,
                    entity_kind: kind,
                    page: '1',
                    page_size: '50',
                    org_id: '3',
                })),
                { url: ORGANIZATION_FILES_URL, parent_path: '', org_id: '3' },
            ])
        );
        expect(opening).toHaveLength(FLAT_KINDS.length + 1);
        answerOrganizationOpening(opening);

        expect(completed).toBe(true);
        expect([draft.itemName('flow', 1), draft.itemName('file', 10)]).toEqual(['Billing', 'hr']);

        loader.searchFiles('plan').subscribe();
        const search = http.expectOne((candidate) => candidate.url === ORGANIZATION_FILES_URL);
        expect(params(search)).toEqual({ search: 'plan', org_id: '3' });
        search.flush(fileRows([{ ...file(11, 'hr/plan.csv'), actions: [] }]));

        expect(draft.itemName('file', 11)).toBe('plan.csv');
    });

    it('writes nothing from an organization left before its rows came in', () => {
        loader.openRole({ orgId: 3 }).subscribe();
        const leftOrganization = http.match(() => true);
        loader.openRole({ orgId: 4 }).subscribe();
        const chosenOrganization = http.match(() => true);

        answerOrganizationOpening(leftOrganization);

        // Saved Default Actions hold no Edit and the chosen organization's flows are not in yet: "some".
        expect({
            billing: draft.itemName('flow', 1),
            hr: draft.itemName('file', 10),
            flowsEdit: draft.topState(ResourceCode.Flows, Update),
        }).toEqual({ billing: null, hr: null, flowsEdit: 'some' });
        chosenOrganization.forEach((request) => expect(params(request)['org_id']).toBe('4'));
        answerOrganizationOpening(chosenOrganization);
    });

    it("adds a later page's rows and keeps the first page's summary, which a later page does not carry", () => {
        openRole();

        loader.loadEntityPage('flow', 2, '').subscribe();
        const second = expectEntityCall('flow');
        expect(params(second)).toEqual({ entity_kind: 'flow', page: '2', page_size: '50', org_id: '3' });
        second.flush(entityPage([flow(2, 'Refunds')], null));

        expect(draft.itemName('flow', 2)).toBe('Refunds');
        // Payroll's rule, known from the first page's summary only, is still counted.
        expect(draft.hasOwnRules('flow')).toBe(true);
    });

    it('loads every page of a kind at the largest page size, and completes once the last one is in', () => {
        openRole();
        let completed = false;

        loader.loadEveryEntityPage('flow').subscribe({ complete: () => (completed = true) });
        const first = expectEntityCall('flow');
        expect(params(first)).toEqual({ entity_kind: 'flow', page: '1', page_size: '200', org_id: '3' });
        first.flush(entityPage([flow(1, 'Billing')], ONE_FLOW_RULE, `${ITEMS_URL}?page=2`));
        expect(completed).toBe(false);
        const second = expectEntityCall('flow');
        expect(params(second)).toEqual({ entity_kind: 'flow', page: '2', page_size: '200', org_id: '3' });
        second.flush(entityPage([flow(2, 'Payroll')], null));

        expect(completed).toBe(true);
        expect(draft.itemName('flow', 2)).toBe('Payroll');
        expect(draft.hasOwnRules('flow')).toBe(true);
    });

    it.each([
        {
            load: 'a folder',
            run: (rowsLoader: RoleAccessRowsLoader): Observable<unknown> => rowsLoader.loadFolder('hr/'),
            query: { parent_path: 'hr/', org_id: '3' },
        },
        {
            load: 'a file search',
            run: (rowsLoader: RoleAccessRowsLoader): Observable<unknown> => rowsLoader.searchFiles('plan'),
            query: { search: 'plan', org_id: '3' },
        },
    ])('loads the rows of $load into the draft', ({ run, query }) => {
        openRole();

        run(loader).subscribe();
        const request = http.expectOne((candidate) => candidate.url === FILES_URL);
        expect(params(request)).toEqual(query);
        request.flush(fileRows([file(11, 'hr/plan.csv')]));

        expect(draft.itemName('file', 11)).toBe('plan.csv');
    });
});
