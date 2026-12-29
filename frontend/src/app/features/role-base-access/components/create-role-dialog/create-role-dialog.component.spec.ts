import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { SelectComponent } from '@shared/components';
import {
    ActionCode,
    CatalogResourceType,
    CatalogResponse,
    EntityKind,
    GetRoleResponse,
    OwnRuleSummary,
    ResourceCode,
    RoleEntityPermissionRow,
    RoleFileEntityPermissionRow,
} from '@shared/models';
import {
    ROLE_PERMISSION_EXTENSIONS,
    RolePermissionExtension,
    RolePermissionExtensionError,
    RolePermissionExtensionGrant,
    RolePermissionExtensionRoleState,
    RolePermissionExtensionRow,
} from '@shared/services';
import { Observable, of, Subject, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import {
    closeResults,
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { entityRefusalEnvelope, errorEnvelope } from '../../../../shared/testing/error-envelope.testing';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import { CreateRoleDialogComponent, CreateRoleDialogData } from './create-role-dialog.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const CATALOG: CatalogResponse = {
    actions: [
        { code: ActionCode.Read, label: 'View', bit: 1 },
        { code: ActionCode.Create, label: 'Create', bit: 2 },
        { code: ActionCode.Update, label: 'Edit', bit: 4 },
    ],
    resource_types: [
        {
            code: ResourceCode.Flows,
            label: 'Flows',
            group: 'workspace',
            description: 'Flows of the organization.',
            applicable_actions: [ActionCode.Read, ActionCode.Create, ActionCode.Update],
            platform_actions: [],
            entity_actions: [],
            recommended_with: {
                [ActionCode.Create]: [],
                [ActionCode.Read]: [],
                [ActionCode.Update]: [],
                [ActionCode.Delete]: [],
                [ActionCode.Export]: [],
                [ActionCode.Use]: [],
                [ActionCode.List]: [],
            },
        },
    ],
};

/** A row the fake extension adds: View and Edit, of which the actor may grant View only. */
const WEATHER_ROW: RolePermissionExtensionRow = {
    code: 'plugin:weather',
    label: 'Weather',
    description: '',
    iconUrl: '/icons/weather.svg',
    actions: [
        { action: ActionCode.Read, description: 'Open Weather.', requires: [] },
        { action: ActionCode.Update, description: 'Change places.', requires: [ActionCode.Read] },
    ],
    grantable: [ActionCode.Read],
};

const ORG_A = { id: 1, name: 'Org A' };
const ORG_B = { id: 2, name: 'Org B' };
const ROLES_URL = '/api/admin/roles/';
const ROLE_URL = `${ROLES_URL}7/`;

function role(overrides: Partial<GetRoleResponse> = {}): GetRoleResponse {
    return {
        id: 7,
        name: 'Forecasters',
        description: null,
        is_built_in: false,
        scope: 'org',
        org_id: ORG_A.id,
        org: ORG_A,
        assigned_count: 0,
        permissions: [{ resource_type: ResourceCode.Flows, actions: [ActionCode.Read] }],
        ...overrides,
    };
}

function stateWith(granted: RolePermissionExtensionGrant[]): RolePermissionExtensionRoleState {
    return { rows: [WEATHER_ROW], granted, editable: true };
}

/** A fake extension: role-base-access only ever sees the token's contract. */
function createExtension() {
    return {
        groupKey: 'plugins',
        groupLabel: 'Plugins',
        groupIconClass: 'ti ti-puzzle',
        isActive: vi.fn(() => true),
        rowsForOrg: vi.fn<(orgId: number) => Observable<RolePermissionExtensionRow[]>>(() => of([WEATHER_ROW])),
        roleState: vi.fn<(roleId: number, orgId?: number) => Observable<RolePermissionExtensionRoleState>>(() =>
            of(stateWith([{ code: WEATHER_ROW.code, actions: [ActionCode.Read] }]))
        ),
        saveRole: vi.fn<
            (roleId: number, granted: RolePermissionExtensionGrant[]) => Observable<RolePermissionExtensionRoleState>
        >((_roleId, granted) => of(stateWith(granted))),
    } satisfies RolePermissionExtension;
}

describe('CreateRoleDialogComponent with extension rows', () => {
    let fixture: ComponentFixture<CreateRoleDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: FakeDialogRef;
    let extension: ReturnType<typeof createExtension>;
    let toast: { success: Mock; error: Mock };

    function render(data: CreateRoleDialogData): void {
        TestBed.configureTestingModule({
            imports: [CreateRoleDialogComponent],
            providers: [
                // The role's items load from the API; `settle` answers that there are none.
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
                { provide: Dialog, useValue: { open: vi.fn() } },
                {
                    provide: PermissionsService,
                    useValue: {
                        active: signal(null),
                        catalog: signal(CATALOG),
                        loadCatalog: () => of(CATALOG),
                        isSuperadmin: false,
                        // The actor may view and create flows in Org A, not edit them.
                        canInOrg: (_orgId: number, _resource: ResourceCode, action: ActionCode) =>
                            action !== ActionCode.Update,
                        orgsWith: () => [ORG_A],
                    },
                },
                { provide: OrganizationsStorageService, useValue: { getOrganizations: () => of([]) } },
                { provide: ToastService, useValue: toast },
                { provide: ROLE_PERMISSION_EXTENSIONS, useValue: [extension] },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CreateRoleDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        settle();
    }

    /** Also answers a load of the role's items (none): the table shows once they have landed. */
    function settle(): void {
        fixture.detectChanges();
        for (const request of http.match((candidate) => candidate.url.includes('/entity-permissions/'))) {
            request.flush({ count: 0, next: null, previous: null, results: [] });
        }
        TestBed.tick();
        fixture.detectChanges();
    }

    /** The cells of a row, one per catalog action (View, Create, Edit). */
    function cells(code: string): HTMLElement[] {
        return Array.from(element.querySelectorAll<HTMLElement>(`[data-resource-code="${code}"] .action-cell`));
    }

    function cellBox(code: string, column: number): HTMLInputElement | null {
        return cells(code)[column].querySelector<HTMLInputElement>('input[type="checkbox"]');
    }

    function clickPrimary(): void {
        element.querySelector<HTMLButtonElement>('header app-button[type="primary"] button')!.click();
        settle();
    }

    function typeName(name: string): void {
        const input = element.querySelector<HTMLInputElement>('[data-test="role-dialog-name-input"] input')!;
        input.value = name;
        input.dispatchEvent(new Event('input'));
        settle();
    }

    function tickCell(code: string, column: number): void {
        cellBox(code, column)!.click();
        settle();
    }

    /**
     * Answers the role request the dialog sent with `response`; returns the body it sent. An update is a dry run
     * first, answered here with no summary lines, so the save goes through without asking.
     */
    function flushRoleSave(method: 'POST' | 'PATCH', response: GetRoleResponse = role()): unknown {
        if (method === 'PATCH') {
            http.expectOne((candidate) => candidate.params.get('dry_run') === 'true').flush({
                changed: true,
                summary: [],
            });
            settle();
        }
        const request = http.expectOne({ method, url: method === 'POST' ? ROLES_URL : ROLE_URL });
        request.flush(response);
        settle();
        return request.request.body;
    }

    function clickButton(text: string): void {
        Array.from(element.querySelectorAll<HTMLButtonElement>('button'))
            .find((button) => button.textContent?.trim() === text)!
            .click();
        settle();
    }

    function title(): string | undefined {
        return element.querySelector('h2.dialog-shell__title')?.textContent?.trim();
    }

    function headerButton(text: string): HTMLButtonElement {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('header button')).find(
            (button) => button.textContent?.trim() === text
        )!;
    }

    function ticked(code: string): boolean[] {
        return [0, 2].map((column) => cellBox(code, column)!.checked);
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
        extension = createExtension();
        toast = { success: vi.fn(), error: vi.fn() };
    });

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    /** The role holds View and Edit on Weather; the actor may grant View only. */
    function renderHoldingEdit(): void {
        extension.roleState.mockReturnValueOnce(
            of(stateWith([{ code: WEATHER_ROW.code, actions: [ActionCode.Read, ActionCode.Update] }]))
        );
        render({ role: role() });
    }

    it('creates the role first, without the extension cells, then saves the extension rows and stays on the new role', () => {
        render({ preselectedOrgId: ORG_A.id });
        typeName('Forecasters');
        tickCell(WEATHER_ROW.code, 0);

        clickPrimary();
        const request = http.expectOne({ method: 'POST', url: ROLES_URL });

        expect(request.request.body).toEqual({
            org_id: ORG_A.id,
            name: 'Forecasters',
            description: null,
            permissions: [],
        });
        expect(extension.saveRole).not.toHaveBeenCalled();

        request.flush(role());
        settle();

        expect(extension.saveRole).toHaveBeenCalledWith(7, [{ code: WEATHER_ROW.code, actions: [ActionCode.Read] }]);
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(title()).toBe('Edit role in Org A');
        expect(toast.success).toHaveBeenCalledWith('Role created');

        fixture.componentInstance.onCancel();

        expect(dialogRef.close).toHaveBeenCalledWith({ action: 'created', role: role() });
    });

    it('saves every row of the extension when one of them changed', () => {
        render({ role: role() });

        tickCell(WEATHER_ROW.code, 0);
        clickPrimary();
        flushRoleSave('PATCH');

        expect(extension.saveRole).toHaveBeenCalledWith(7, [{ code: WEATHER_ROW.code, actions: [] }]);
    });

    it("leaves cells outside the actor's ceiling untouched by Clear All and Select All, so nothing is saved for them", () => {
        renderHoldingEdit();

        clickButton('Clear all');
        expect(ticked(WEATHER_ROW.code)).toEqual([true, true]);
        clickButton('Select all');
        expect(ticked(WEATHER_ROW.code)).toEqual([true, true]);

        clickPrimary();
        flushRoleSave('PATCH');

        expect(extension.saveRole).not.toHaveBeenCalled();
    });

    it("disables the extension cells outside the actor's ceiling", () => {
        render({ preselectedOrgId: ORG_A.id });

        expect(cellBox(WEATHER_ROW.code, 0)!.disabled).toBe(false);
        expect(cellBox(WEATHER_ROW.code, 2)!.disabled).toBe(true);
    });

    it('keeps View, which the held Edit requires, ticked and disabled when Edit is outside the ceiling', () => {
        renderHoldingEdit();

        expect(ticked(WEATHER_ROW.code)).toEqual([true, true]);
        expect(cellBox(WEATHER_ROW.code, 0)!.disabled).toBe(true);
        expect(cellBox(WEATHER_ROW.code, 2)!.disabled).toBe(true);
    });

    it('switches to editing the created role when its extension rows fail, and updates it on the next Save', () => {
        render({ preselectedOrgId: ORG_A.id });
        typeName('Forecasters');
        tickCell(WEATHER_ROW.code, 0);
        extension.saveRole.mockReturnValueOnce(
            throwError(() => new RolePermissionExtensionError("You can't give plugin permissions you don't have."))
        );

        clickPrimary();
        flushRoleSave('POST');

        expect(dialogRef.close).not.toHaveBeenCalled();

        clickPrimary();

        // An update of the role already created, not a second POST; its access did not change, so none is sent.
        expect(flushRoleSave('PATCH')).toEqual({ name: 'Forecasters', description: null });
        expect(extension.saveRole).toHaveBeenCalledTimes(2);
        expect(extension.saveRole).toHaveBeenLastCalledWith(7, [
            { code: WEATHER_ROW.code, actions: [ActionCode.Read] },
        ]);
        expect(dialogRef.close).toHaveBeenCalledWith({ action: 'created', role: role() });
    });

    it.each<[string, () => void]>([
        ['Cancel', () => headerButton('Cancel').click()],
        [
            'Escape',
            () => dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })),
        ],
    ])('reports the created role when the dialog is closed by %s after a failed extension save', (_case, dismiss) => {
        render({ preselectedOrgId: ORG_A.id });
        typeName('Forecasters');
        tickCell(WEATHER_ROW.code, 0);
        extension.saveRole.mockReturnValueOnce(throwError(() => new RolePermissionExtensionError('Refused.')));
        clickPrimary();
        flushRoleSave('POST');

        dismiss();

        expect(closeResults(dialogRef.close)).toEqual([{ action: 'created', role: role() }]);
    });

    it("skips the extension save when nothing in the role's extension rows changed", () => {
        render({ role: role() });

        expect(cellBox(WEATHER_ROW.code, 0)!.checked).toBe(true);

        clickPrimary();
        flushRoleSave('PATCH');

        expect(extension.saveRole).not.toHaveBeenCalled();
        expect(dialogRef.close).toHaveBeenCalledWith({ action: 'updated', role: role() });
    });

    it('keeps read-only extension rows untouched by Clear All, so nothing is saved for them', () => {
        extension.roleState.mockReturnValueOnce(
            of({ ...stateWith([{ code: WEATHER_ROW.code, actions: [ActionCode.Read] }]), editable: false })
        );
        render({ role: role() });

        expect(cellBox(WEATHER_ROW.code, 0)!.disabled).toBe(true);
        clickButton('Clear all');
        clickPrimary();
        flushRoleSave('PATCH');

        expect(extension.saveRole).not.toHaveBeenCalled();
    });

    it('saves the role without the extension rows when they could not be loaded', () => {
        extension.rowsForOrg.mockReturnValueOnce(
            throwError(() => new RolePermissionExtensionError("Couldn't load the plugin permissions."))
        );
        render({ preselectedOrgId: ORG_A.id });
        typeName('Forecasters');

        clickPrimary();
        flushRoleSave('POST');

        expect(extension.saveRole).not.toHaveBeenCalled();
    });

    it('keeps Save disabled while the extension rows load', () => {
        const rows = new Subject<RolePermissionExtensionRow[]>();
        extension.rowsForOrg.mockReturnValueOnce(rows);
        render({ preselectedOrgId: ORG_A.id });
        typeName('Forecasters');

        expect(headerButton('Create').disabled).toBe(true);

        rows.next([WEATHER_ROW]);
        rows.complete();
        settle();

        expect(headerButton('Create').disabled).toBe(false);
    });

    describe('required actions', () => {
        const FULLY_GRANTABLE: RolePermissionExtensionRow = {
            ...WEATHER_ROW,
            grantable: [ActionCode.Read, ActionCode.Update],
        };

        it('ticks View along with Edit, and clears Edit with View', () => {
            extension.rowsForOrg.mockReturnValueOnce(of([FULLY_GRANTABLE]));
            render({ preselectedOrgId: ORG_A.id });

            tickCell(WEATHER_ROW.code, 2);
            expect(ticked(WEATHER_ROW.code)).toEqual([true, true]);

            tickCell(WEATHER_ROW.code, 0);
            expect(ticked(WEATHER_ROW.code)).toEqual([false, false]);
        });

        it('cannot tick an action whose required action is outside the ceiling and not held', () => {
            extension.rowsForOrg.mockReturnValueOnce(of([{ ...WEATHER_ROW, grantable: [ActionCode.Update] }]));
            render({ preselectedOrgId: ORG_A.id });

            expect(cellBox(WEATHER_ROW.code, 0)!.disabled).toBe(true);
            expect(cellBox(WEATHER_ROW.code, 2)!.disabled).toBe(true);
        });
    });
});

const ITEMS_URL = `${ROLES_URL}7/entity-permissions/`;
/** The items of an organization for a role not created yet. */
const ORGANIZATION_ITEMS_URL = `${ROLES_URL}entity-permissions/`;
const FLAT_KINDS: EntityKind[] = ['flow', 'agent', 'python_tool', 'mcp_tool', 'knowledge_source', 'secret'];

function catalogType(
    code: ResourceCode,
    label: string,
    actions: ActionCode[],
    recommendedWith: Partial<CatalogResourceType['recommended_with']> = {}
): CatalogResourceType {
    return {
        code,
        label,
        group: 'workspace',
        description: '',
        applicable_actions: actions,
        platform_actions: [],
        entity_actions: actions,
        recommended_with: {
            [ActionCode.Create]: [],
            [ActionCode.Read]: [],
            [ActionCode.Update]: [],
            [ActionCode.Delete]: [],
            [ActionCode.Export]: [],
            [ActionCode.Use]: [],
            [ActionCode.List]: [],
            ...recommendedWith,
        },
    };
}

/** Columns View, Edit, Export, Create; flows and files have rules on single items. Exporting flows needs View on
 *  files, so ticking Export on flows raises a related-permission warning. */
const RULES_CATALOG: CatalogResponse = {
    actions: [
        { code: ActionCode.Read, label: 'View', bit: 1 },
        { code: ActionCode.Update, label: 'Edit', bit: 4 },
        { code: ActionCode.Export, label: 'Export', bit: 16 },
        { code: ActionCode.Create, label: 'Create', bit: 2 },
    ],
    resource_types: [
        catalogType(ResourceCode.Flows, 'Flows', [ActionCode.Read, ActionCode.Update, ActionCode.Export], {
            [ActionCode.Export]: [{ resource_type: ResourceCode.Files, action: ActionCode.Read }],
        }),
        catalogType(ResourceCode.Files, 'Files', [ActionCode.Read, ActionCode.Update, ActionCode.Create]),
    ],
};

/** The group of both types, as its header boxes name it. */
const GROUP_LABEL = 'Organization Resources';

function flowRow(
    entityId: number,
    name: string,
    source: RoleEntityPermissionRow['source'],
    actions: ActionCode[]
): RoleEntityPermissionRow {
    return {
        entity_id: entityId,
        name,
        source,
        actions,
        editable_actions: [ActionCode.Read, ActionCode.Update, ActionCode.Export],
    };
}

/** Billing holds Edit by its own rule; Payroll follows the Default Actions (View). */
const FLOWS: RoleEntityPermissionRow[] = [
    flowRow(1, 'Billing', 'own', [ActionCode.Read, ActionCode.Update]),
    flowRow(2, 'Payroll', 'default_actions', [ActionCode.Read]),
];

/** A folder at the root of the files, following the Default Actions. */
function fileFolder(entityId: number, path: string): RoleFileEntityPermissionRow {
    return {
        entity_id: entityId,
        name: path.replace(/\/$/, ''),
        path,
        item_type: 'folder',
        actions: [ActionCode.Read],
        source: 'default_actions',
        editable_actions: [ActionCode.Read, ActionCode.Update, ActionCode.Create],
        inherited_from: null,
        items_inside_differ: false,
        own_rules_inside: 0,
    };
}

/** Billing is the one own rule of the flows. */
const FLOWS_SUMMARY: OwnRuleSummary = {
    rules: 1,
    rules_with_action: { [ActionCode.Read]: 1, [ActionCode.Update]: 1 },
    rules_without_action: { [ActionCode.Export]: 1 },
    has_items_without_rule: true,
};

/** One own rule of files, deep inside a folder that is not loaded: View only. */
const FILES_SUMMARY: OwnRuleSummary = {
    rules: 1,
    rules_with_action: { [ActionCode.Read]: 1 },
    rules_without_action: { [ActionCode.Update]: 1, [ActionCode.Create]: 1 },
    has_items_without_rule: true,
};

const NO_RULES: OwnRuleSummary = {
    rules: 0,
    rules_with_action: {},
    rules_without_action: {},
    has_items_without_rule: true,
};

describe('CreateRoleDialogComponent rules on single items', () => {
    let fixture: ComponentFixture<CreateRoleDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: FakeDialogRef;
    let toast: { success: Mock; error: Mock };

    /** The role holds View on flows by its Default Actions. */
    const EDITED_ROLE = role();
    /** The first page of flows the server lists now: set by each item load, answered to every expand of Flows. */
    let flowsOnServer: { rows: RoleEntityPermissionRow[]; summary: OwnRuleSummary };

    function render(data: CreateRoleDialogData): void {
        TestBed.configureTestingModule({
            imports: [CreateRoleDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
                {
                    provide: PermissionsService,
                    useValue: {
                        catalog: signal(RULES_CATALOG),
                        loadCatalog: () => of(RULES_CATALOG),
                        active: signal(null),
                        isSuperadmin: false,
                        canInOrg: () => true,
                        orgsWith: () => [ORG_A, ORG_B],
                    },
                },
                { provide: OrganizationsStorageService, useValue: { getOrganizations: () => of([]) } },
                { provide: ToastService, useValue: toast },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CreateRoleDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        settle();
    }

    function settle(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    /** Answers the one load of the role's items: the first page of every flat kind (flows given), and the files root,
     *  each with the summary of the whole kind. `failedKind` answers with a server error instead. */
    function answerItemLoad(failedKind: EntityKind | null = null): void {
        flowsOnServer = { rows: FLOWS, summary: FLOWS_SUMMARY };
        for (const kind of FLAT_KINDS) {
            const request = expectFirstPage(kind);
            if (kind === failedKind) {
                request.flush('Server error', { status: 500, statusText: 'Server Error' });
                continue;
            }
            request.flush({
                count: kind === 'flow' ? FLOWS.length : 0,
                next: null,
                previous: null,
                results: kind === 'flow' ? FLOWS : [],
                own_rule_summary: kind === 'flow' ? FLOWS_SUMMARY : NO_RULES,
            });
        }
        http.expectOne((candidate) => candidate.url === `${ITEMS_URL}files/`).flush({
            results: [],
            own_rule_summary: FILES_SUMMARY,
            more_matches: false,
        });
        settle();
    }

    /** The first page of a kind: the one request the dialog's opening load and the type's list share. */
    function expectFirstPage(kind: EntityKind): TestRequest {
        const request = http.expectOne(
            (candidate) => candidate.url === ITEMS_URL && candidate.params.get('entity_kind') === kind
        );
        const params = Object.fromEntries(
            request.request.params.keys().map((key) => [key, request.request.params.get(key)])
        );
        expect(params).toEqual({ entity_kind: kind, page: '1', page_size: '50' });
        return request;
    }

    /** Answers the load of an organization's items for a role being created: the first page of every flat kind
     *  (flows given) and the files root, without a role. An existing item gets nothing from that role. */
    function answerOrganizationItemLoad(orgId: number, flows: RoleEntityPermissionRow[]): void {
        flowsOnServer = { rows: flows, summary: NO_RULES };
        for (const kind of FLAT_KINDS) {
            const request = http.expectOne(
                (candidate) => candidate.url === ORGANIZATION_ITEMS_URL && candidate.params.get('entity_kind') === kind
            );
            const params = Object.fromEntries(
                request.request.params.keys().map((key) => [key, request.request.params.get(key)])
            );
            expect(params).toEqual({ entity_kind: kind, page: '1', page_size: '50', org_id: String(orgId) });
            const results = kind === 'flow' ? flows : [];
            request.flush({ count: results.length, next: null, previous: null, results, own_rule_summary: NO_RULES });
        }
        const root = http.expectOne((candidate) => candidate.url === `${ORGANIZATION_ITEMS_URL}files/`);
        expect([root.request.params.get('parent_path'), root.request.params.get('org_id')]).toEqual([
            '',
            String(orgId),
        ]);
        root.flush({ results: [], own_rule_summary: NO_RULES, more_matches: false });
        settle();
    }

    /** Opens the dialog on a new role in Org A, whose one existing flow, Payroll, the role does not reach. */
    function renderCreating(): void {
        render({ preselectedOrgId: ORG_A.id });
        answerOrganizationItemLoad(ORG_A.id, [flowRow(2, 'Payroll', 'default_actions', [])]);
        fixture.componentInstance.form.controls.name.setValue('Forecasters');
    }

    function renderEditing(data: CreateRoleDialogData = { role: EDITED_ROLE }): void {
        render(data);
        answerItemLoad();
    }

    /** View, Edit, Export, Create of a type's row. */
    function cellBox(code: string, column: number): HTMLInputElement {
        return element
            .querySelectorAll<HTMLElement>(`[data-resource-code="${code}"] .action-cell`)
            [column].querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    }

    function labelledBox(label: string): HTMLInputElement {
        return element.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
    }

    function tableButton(text: string): HTMLButtonElement {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('app-permissions-table button')).find(
            (button) => button.textContent?.trim() === text
        )!;
    }

    function resetAllButton(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('app-permissions-table button[aria-label="Reset all"]')!;
    }

    /** Clicks the expand button of a type: opens its rules on single items, or closes them. */
    function toggleItems(code: ResourceCode): void {
        element.querySelector<HTMLButtonElement>(`[data-resource-code="${code}"] .expand-button`)!.click();
        settle();
    }

    /** Opens the flows' rules on single items. Every opening asks for their first page again, of the role or of the
     *  organization of a role being created; it is answered with what the server lists now. */
    function openFlowItems(): void {
        toggleItems(ResourceCode.Flows);
        const request = http.expectOne(
            (candidate) =>
                (candidate.url === ITEMS_URL || candidate.url === ORGANIZATION_ITEMS_URL) &&
                candidate.params.get('entity_kind') === 'flow'
        );
        expect([request.request.params.get('page'), request.request.params.get('search')]).toEqual(['1', null]);
        const { rows, summary } = flowsOnServer;
        request.flush({ count: rows.length, next: null, previous: null, results: rows, own_rule_summary: summary });
        settle();
    }

    /** Opens the files' tree; every opening asks for the root folder again, answered with these items. */
    function openFileItems(rootItems: RoleFileEntityPermissionRow[]): void {
        toggleItems(ResourceCode.Files);
        const request = http.expectOne((candidate) => candidate.url === `${ITEMS_URL}files/`);
        expect(request.request.params.get('parent_path')).toBe('');
        request.flush({ results: rootItems, own_rule_summary: FILES_SUMMARY, more_matches: false });
        settle();
    }

    /** A box of the open type's row for new items (View, Edit, Export, Create). */
    function newItemsBox(column: number): HTMLInputElement {
        return element
            .querySelectorAll<HTMLElement>('.row-expansion app-role-access-row.default-actions-row .action-cell')
            [column].querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    }

    function itemRow(name: string): HTMLElement | undefined {
        return Array.from(element.querySelectorAll<HTMLElement>('app-role-access-row')).find(
            (row) => row.querySelector('.name-text')?.textContent?.trim() === name
        );
    }

    function chooseOrganization(orgId: number): void {
        fixture.debugElement
            .query(By.css('[data-test="role-dialog-organization-select"]'))
            .injector.get(SelectComponent)
            .changed.emit(orgId);
        settle();
    }

    function primaryButton(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('header app-button[type="primary"] button')!;
    }

    function clickPrimary(): void {
        primaryButton().click();
        settle();
    }

    function expectDryRun(): TestRequest {
        const request = http.expectOne(
            (candidate) => candidate.url === `${ROLES_URL}7/` && candidate.params.get('dry_run') === 'true'
        );
        expect(request.request.method).toBe('PATCH');
        return request;
    }

    function expectSave(): TestRequest {
        return http.expectOne(
            (candidate) =>
                candidate.method === 'PATCH' && candidate.url === `${ROLES_URL}7/` && !candidate.params.has('dry_run')
        );
    }

    function summaryButton(text: string): HTMLButtonElement | undefined {
        return Array.from(
            document.querySelectorAll<HTMLButtonElement>('app-role-permissions-save-summary-dialog button')
        ).find((button) => button.textContent?.trim() === text);
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
        toast = { success: vi.fn(), error: vi.fn() };
    });

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    it('shows per type whether all, some or none of the items hold an action, from the loaded rows and the summary of the rest', () => {
        renderEditing();

        const flowCells = [0, 1, 2].map((column) => cellBox(ResourceCode.Flows, column));
        expect(flowCells.map((box) => [box.checked, box.indeterminate])).toEqual([
            [true, false],
            [false, true],
            [false, false],
        ]);
        const filesView = cellBox(ResourceCode.Files, 0);
        expect([filesView.checked, filesView.indeterminate]).toEqual([false, true]);
    });

    const EVERY_FLOW_ACTION = { entity_kind: 'flow', actions: [ActionCode.Read, ActionCode.Update, ActionCode.Export] };
    // A folder keeps Create when View is taken off it (a drop box).
    const EVERY_FILE_ACTION_BUT_CREATE = { entity_kind: 'file', actions: [ActionCode.Read, ActionCode.Update] };

    it.each([
        {
            click: 'the View cell (every flow holds it)',
            box: () => cellBox(ResourceCode.Flows, 0),
            give: undefined,
            remove: [EVERY_FLOW_ACTION],
        },
        {
            click: 'the Edit cell (some flows hold it)',
            box: () => cellBox(ResourceCode.Flows, 1),
            give: [{ entity_kind: 'flow', actions: [ActionCode.Read, ActionCode.Update] }],
            remove: undefined,
        },
        {
            click: 'the Export cell (no flow holds it)',
            box: () => cellBox(ResourceCode.Flows, 2),
            give: [{ entity_kind: 'flow', actions: [ActionCode.Read, ActionCode.Export] }],
            remove: undefined,
        },
        {
            click: 'the Flows row box',
            box: () => labelledBox('All Flows permissions'),
            give: undefined,
            remove: [EVERY_FLOW_ACTION],
        },
        {
            click: 'the group box',
            box: () => labelledBox(`All ${GROUP_LABEL} permissions`),
            give: undefined,
            remove: [EVERY_FLOW_ACTION, EVERY_FILE_ACTION_BUT_CREATE],
        },
        {
            click: 'the group BULK SELECT box of Edit',
            box: () => labelledBox(`Edit for all ${GROUP_LABEL}`),
            give: [
                { entity_kind: 'flow', actions: [ActionCode.Read, ActionCode.Update] },
                { entity_kind: 'file', actions: [ActionCode.Read, ActionCode.Update] },
            ],
            remove: undefined,
        },
        {
            click: 'Clear all',
            box: () => tableButton('Clear all'),
            give: undefined,
            remove: [EVERY_FLOW_ACTION, EVERY_FILE_ACTION_BUT_CREATE],
        },
        {
            click: 'Select all',
            box: () => tableButton('Select all'),
            give: [
                { entity_kind: 'flow', actions: [ActionCode.Read, ActionCode.Update, ActionCode.Export] },
                { entity_kind: 'file', actions: [ActionCode.Create, ActionCode.Read, ActionCode.Update] },
            ],
            remove: undefined,
        },
    ])(
        'saves a click on $click as a top click: on every item of the type, not item by item',
        ({ box, give, remove }) => {
            renderEditing();

            box().click();
            settle();
            clickPrimary();

            const body = expectDryRun().request.body;
            expect({
                give: body.give_actions_everywhere,
                remove: body.remove_actions_everywhere,
                items: body.entity_permission_changes,
            }).toEqual({ give, remove, items: undefined });
        }
    );

    it('lets the last top click on an action win: View off everywhere, then on again, gives View back and keeps the rest off', () => {
        renderEditing();

        cellBox(ResourceCode.Flows, 0).click();
        settle();
        cellBox(ResourceCode.Flows, 0).click();
        settle();
        clickPrimary();

        expect(expectDryRun().request.body).toEqual({
            name: 'Forecasters',
            description: null,
            give_actions_everywhere: [{ entity_kind: 'flow', actions: [ActionCode.Read] }],
            remove_actions_everywhere: [{ entity_kind: 'flow', actions: [ActionCode.Update, ActionCode.Export] }],
        });
    });

    it('takes every action but Create off every file when View is unticked on files, and empties their Default Actions', () => {
        renderEditing({
            role: role({
                permissions: [
                    { resource_type: ResourceCode.Flows, actions: [ActionCode.Read] },
                    {
                        resource_type: ResourceCode.Files,
                        actions: [ActionCode.Read, ActionCode.Update, ActionCode.Create],
                    },
                ],
            }),
        });

        cellBox(ResourceCode.Files, 0).click();
        settle();
        clickPrimary();

        const body = expectDryRun().request.body;
        expect(body.remove_actions_everywhere).toEqual([EVERY_FILE_ACTION_BUT_CREATE]);
        expect(body.permissions).toContainEqual({ resource_type: ResourceCode.Files, actions: [] });
    });

    it('inserts no element between the rows when a box is ticked, also when the tick raises a related-permission warning', () => {
        renderEditing();
        openFlowItems();
        /** Every element at the level of the rows, and what sits around the table. */
        const rowLevel = (): Element[] => {
            const containers = new Set<Element>([element.querySelector('.content')!]);
            element.querySelectorAll('app-role-access-row').forEach((row) => containers.add(row.parentElement!));
            return [...containers].flatMap((container) => Array.from(container.children));
        };
        const flowsRowText = (): string =>
            (element.querySelector(`[data-resource-code="${ResourceCode.Flows}"]`)?.textContent ?? '').replace(
                /\s+/g,
                ' '
            );
        const before = rowLevel();
        expect(before.some((found) => found.matches('app-role-access-row.default-actions-row'))).toBe(true);
        expect(flowsRowText()).not.toContain('Also needs');

        // Export on flows needs View on files: the first tick raises the warning, the rest keep it.
        const boxes: [string, () => HTMLInputElement][] = [
            ['Flows: Export', () => labelledBox('Flows: Export')],
            ['Edit for future flows', () => newItemsBox(1)],
            ['Payroll: Export', () => labelledBox('Payroll: Export')],
        ];
        for (const [label, boxOf] of boxes) {
            boxOf().click();
            settle();

            const after = rowLevel();
            expect({
                label,
                count: after.length,
                same: after.every((found, index) => found === before[index]),
                warningInFlowsRow: flowsRowText().includes('Also needs Files: View'),
            }).toEqual({ label, count: before.length, same: true, warningInFlowsRow: true });
        }
    });

    describe('saving', () => {
        /** Ticks Export for every flow (Default Actions and every item), then saves. */
        function changeAndSave(): void {
            renderEditing();
            cellBox(ResourceCode.Flows, 2).click();
            settle();
            clickPrimary();
        }

        const EXPORT_EVERYWHERE = {
            name: 'Forecasters',
            description: null,
            permissions: [
                {
                    resource_type: ResourceCode.Flows,
                    actions: [ActionCode.Read, ActionCode.Export],
                },
            ],
            give_actions_everywhere: [{ entity_kind: 'flow', actions: [ActionCode.Read, ActionCode.Export] }],
            // The Default Actions changed: existing items keep their actions (the row is for new items only).
            keep_existing_item_actions: true,
        };

        it("sends the draft's changes once: the dry run shows its summary, the confirmed save sends the same body", () => {
            changeAndSave();
            const dryRun = expectDryRun();
            expect(dryRun.request.body).toEqual(EXPORT_EVERYWHERE);
            dryRun.flush({ changed: true, summary: ['Export will be given to 3 flows'] });
            settle();

            expect(document.querySelector('app-role-permissions-save-summary-dialog li')?.textContent?.trim()).toBe(
                'Export will be given to 3 flows'
            );
            summaryButton('Save')!.click();
            settle();
            const save = expectSave();
            expect(save.request.body).toEqual(EXPORT_EVERYWHERE);
            save.flush(EDITED_ROLE);
            settle();

            expect(dialogRef.close).toHaveBeenCalledWith({ action: 'updated', role: EDITED_ROLE });
        });

        it('saves nothing when the summary is cancelled, and lets the admin save again', () => {
            changeAndSave();
            expectDryRun().flush({ changed: true, summary: ['Export will be given to 3 flows'] });
            settle();

            summaryButton('Cancel')!.click();
            settle();

            expect(dialogRef.close).not.toHaveBeenCalled();
            expect(primaryButton().disabled).toBe(false);
        });

        it('saves at once when the summary has no lines', () => {
            changeAndSave();
            expectDryRun().flush({ changed: true, summary: [] });
            settle();

            expect(document.querySelector('app-role-permissions-save-summary-dialog')).toBeNull();
            expectSave().flush(EDITED_ROLE);
        });

        it('shows a refusal under the row of the refused items, and the hidden ones above the table', () => {
            changeAndSave();
            expectDryRun().flush(
                entityRefusalEnvelope(
                    'You cannot grant permissions you do not have in this organization.',
                    {
                        denied_entities: [{ entity_type: 'flow', id: 1, name: 'Billing', action: ActionCode.Export }],
                        has_hidden_denied_entities: true,
                    },
                    'permission_escalation_denied'
                ),
                { status: 403, statusText: 'Forbidden' }
            );
            settle();

            expect(element.querySelector('.row-error[role="alert"]')?.textContent).toContain('Flow "Billing"');
            expect(element.querySelector('.permission-notice--error')?.textContent ?? '').toContain(
                "some items you don't have access to"
            );
            expect(toast.error).not.toHaveBeenCalled();
        });

        it('shows the refusal above the table when visible items were left unnamed', () => {
            changeAndSave();
            expectDryRun().flush(
                entityRefusalEnvelope(
                    'You cannot grant permissions you do not have. Not allowed: Flow "Billing" … and 5 more.',
                    {
                        denied_entities: [{ entity_type: 'flow', id: 1, name: 'Billing', action: ActionCode.Export }],
                        more_denied_count: 5,
                    },
                    'permission_escalation_denied'
                ),
                { status: 403, statusText: 'Forbidden' }
            );
            settle();

            expect(element.querySelector('.permission-notice--error')?.textContent).toContain('and 5 more');
        });

        /** Each row's error, by its resource type; a row without one is left out. */
        function rowErrorsByResource(): Record<string, string> {
            return Object.fromEntries(
                Array.from(element.querySelectorAll<HTMLElement>('.row-error')).map((rowError) => [
                    rowError.previousElementSibling?.getAttribute('data-resource-code') ?? '',
                    rowError.textContent?.trim() ?? '',
                ])
            );
        }

        // Payroll's Edit is the one item change sent, at position 0 of `entity_permission_changes`.
        it.each([
            {
                attr: `permissions.${ResourceCode.Flows}`,
                rows: { [ResourceCode.Flows]: 'Edit needs View.' },
                top: undefined,
            },
            {
                attr: 'entity_permission_changes.0',
                rows: { [ResourceCode.Flows]: 'Payroll: Edit needs View.' },
                top: undefined,
            },
            { attr: 'entity_permission_changes.3', rows: {}, top: 'Edit needs View.' },
        ])('places a refused role field $attr by where it points', ({ attr, rows, top }) => {
            renderEditing();
            openFlowItems();
            labelledBox('Payroll: Edit').click();
            settle();
            clickPrimary();

            expectDryRun().flush(errorEnvelope('invalid', 'Edit needs View.', null, attr), {
                status: 400,
                statusText: 'Bad Request',
            });
            settle();

            expect({
                rows: rowErrorsByResource(),
                top: element.querySelector('.permission-notice--error')?.textContent?.trim(),
            }).toEqual({ rows, top });
            expect(toast.error).not.toHaveBeenCalled();
        });
    });

    describe('pointing at what blocks a save', () => {
        // jsdom has no scrollIntoView.
        let scrollIntoView: Mock;
        beforeEach(() => {
            scrollIntoView = vi.fn();
            Element.prototype.scrollIntoView = scrollIntoView;
        });
        afterEach(() => delete (Element.prototype as Partial<Element>).scrollIntoView);

        /** The hover of the primary button (app-button shows its `tooltip` input, also while disabled). */
        function primaryHover(): string {
            return fixture.debugElement
                .query((found) => found.nativeElement === primaryButton())
                .injector.get(MatTooltip).message;
        }

        function nameInput(): HTMLInputElement {
            return element.querySelector<HTMLInputElement>('[data-test="role-dialog-name-input"] input')!;
        }

        function typeName(name: string): void {
            nameInput().value = name;
            nameInput().dispatchEvent(new Event('input'));
            settle();
        }

        /** What the dialog shows between the Role Name input and the Description label. */
        function textUnderRoleName(): string {
            const descriptionLabel = Array.from(element.querySelectorAll('label')).find(
                (label) => label.textContent?.trim() === 'Description'
            )!;
            const range = document.createRange();
            range.setStartAfter(element.querySelector('[data-test="role-dialog-name-input"]')!);
            range.setEndBefore(descriptionLabel);
            return range.toString().trim();
        }

        it.each([
            { organization: null, name: '', hover: 'Choose an organization and enter a role name.' },
            { organization: null, name: 'Forecasters', hover: 'Choose an organization.' },
            { organization: ORG_A.id, name: '', hover: 'Enter a role name.' },
        ])(
            'names what is missing in the hover of the disabled Create: organization $organization, name "$name"',
            ({ organization, name, hover }) => {
                render({});
                if (organization !== null) {
                    chooseOrganization(organization);
                    answerOrganizationItemLoad(organization, []);
                }
                if (name) typeName(name);

                expect({ disabled: primaryButton().disabled, hover: primaryHover() }).toEqual({
                    disabled: true,
                    hover,
                });
            }
        );

        it('shows a role name already used under Role Name and focuses it, without a toast', () => {
            renderCreating();
            settle();
            primaryButton().focus();
            clickPrimary();

            http.expectOne({ method: 'POST', url: ROLES_URL }).flush(
                errorEnvelope('role_name_conflict', 'A role with this name already exists in this organization.'),
                { status: 400, statusText: 'Bad Request' }
            );
            settle();

            expect({
                errorUnderRoleName: textUnderRoleName() !== '',
                focused: document.activeElement === nameInput(),
                toast: toast.error.mock.calls.length,
            }).toEqual({ errorUnderRoleName: true, focused: true, toast: 0 });
        });

        it('scrolls the first refused row of the table into view', () => {
            changeAndSaveEditing();
            // The files are named first in the refusal; the Flows row comes first in the table.
            expectDryRun().flush(
                entityRefusalEnvelope(
                    'You cannot grant permissions you do not have in this organization.',
                    {
                        denied_entities: [
                            { entity_type: 'file', id: 4, name: 'reports/', action: ActionCode.Update },
                            { entity_type: 'flow', id: 1, name: 'Billing', action: ActionCode.Export },
                        ],
                    },
                    'permission_escalation_denied'
                ),
                { status: 403, statusText: 'Forbidden' }
            );
            settle();

            const flowsRow = element.querySelector(`[data-resource-code="${ResourceCode.Flows}"]`)!;
            const flowsRowError = flowsRow.nextElementSibling;
            expect(flowsRowError?.matches('.row-error')).toBe(true);
            expect([flowsRow, flowsRowError]).toContain(scrollIntoView.mock.contexts[0]);
        });

        /** Ticks Export for every flow of the role being edited, then saves. */
        function changeAndSaveEditing(): void {
            renderEditing();
            cellBox(ResourceCode.Flows, 2).click();
            settle();
            clickPrimary();
        }
    });

    describe('keeping the top cells steady while the items reload', () => {
        type CellReading = [checked: boolean, indeterminate: boolean];

        /** [checked, indeterminate] of the Flows View, Edit and Export cells. The flash is the indeterminate box. */
        function flowTopCells(): CellReading[] {
            return [0, 1, 2].map((column) => {
                const box = cellBox(ResourceCode.Flows, column);
                return [box.checked, box.indeterminate];
            });
        }

        /** Answers the first page of every flat kind and the files root one request at a time, reading the Flows top
         *  cells after each answer. */
        function answerEachAndRead(
            itemsUrl: string,
            flows: RoleEntityPermissionRow[],
            flowsSummary: OwnRuleSummary,
            filesSummary: OwnRuleSummary
        ): CellReading[][] {
            const readings: CellReading[][] = [];
            for (const kind of FLAT_KINDS) {
                const results = kind === 'flow' ? flows : [];
                http.expectOne(
                    (candidate) => candidate.url === itemsUrl && candidate.params.get('entity_kind') === kind
                ).flush({
                    count: results.length,
                    next: null,
                    previous: null,
                    results,
                    own_rule_summary: kind === 'flow' ? flowsSummary : NO_RULES,
                });
                settle();
                readings.push(flowTopCells());
            }
            http.expectOne((candidate) => candidate.url === `${itemsUrl}files/`).flush({
                results: [],
                own_rule_summary: filesSummary,
                more_matches: false,
            });
            settle();
            readings.push(flowTopCells());
            return readings;
        }

        /** The readings of a cell that are neither its state before the trigger nor its settled state. */
        function readingsInBetween(
            readings: CellReading[][],
            before: CellReading[],
            settled: CellReading[]
        ): { reading: number; column: number; cell: CellReading }[] {
            const same = (left: CellReading, right: CellReading): boolean =>
                left[0] === right[0] && left[1] === right[1];
            return readings.flatMap((cells, reading) =>
                cells
                    .map((cell, column) => ({ reading, column, cell }))
                    .filter(({ cell, column }) => !same(cell, before[column]) && !same(cell, settled[column]))
            );
        }

        const NONE: CellReading = [false, false];

        it("keeps each Flows top cell at its state before or its settled state while the chosen organization's items load", () => {
            renderCreating();
            const before = flowTopCells();
            expect(before).toEqual([NONE, NONE, NONE]);

            chooseOrganization(ORG_B.id);
            const readings = [
                flowTopCells(),
                ...answerEachAndRead(
                    ORGANIZATION_ITEMS_URL,
                    [flowRow(5, 'Refunds', 'default_actions', [])],
                    NO_RULES,
                    NO_RULES
                ),
            ];

            const settled: CellReading[] = [NONE, NONE, NONE];
            expect(readings.at(-1)).toEqual(settled);
            expect(readingsInBetween(readings, before, settled)).toEqual([]);
        });

        it('keeps each Flows top cell at its state before or its settled state while the created role loads its items', () => {
            renderCreating();
            settle();
            const before = flowTopCells();
            expect(before).toEqual([NONE, NONE, NONE]);

            clickPrimary();
            http.expectOne(ROLES_URL).flush(role());
            settle();
            const readings = [flowTopCells(), ...answerEachAndRead(ITEMS_URL, FLOWS, FLOWS_SUMMARY, FILES_SUMMARY)];

            // Every flow holds View, Billing alone holds Edit, no flow holds Export.
            const settled: CellReading[] = [[true, false], [false, true], NONE];
            expect(readings.at(-1)).toEqual(settled);
            expect(readingsInBetween(readings, before, settled)).toEqual([]);
        });
    });

    it('shows a type whose items failed to load as "some" everywhere, and its list says so with Retry, which loads them', () => {
        render({ role: EDITED_ROLE });
        answerItemLoad('flow');

        const flowCells = [0, 1, 2].map((column) => cellBox(ResourceCode.Flows, column));
        expect(flowCells.map((box) => [box.checked, box.indeterminate])).toEqual([
            [false, true],
            [false, true],
            [false, true],
        ]);

        toggleItems(ResourceCode.Flows);
        expectFirstPage('flow').flush('Server error', { status: 500, statusText: 'Server Error' });
        settle();
        const retry = Array.from(element.querySelectorAll<HTMLButtonElement>('[role="alert"] button')).find(
            (button) => button.textContent?.trim() === 'Retry'
        );
        expect(retry).toBeDefined();

        retry!.click();
        settle();
        expectFirstPage('flow').flush({
            count: FLOWS.length,
            next: null,
            previous: null,
            results: FLOWS,
            own_rule_summary: FLOWS_SUMMARY,
        });
        settle();

        expect(labelledBox('Payroll: View')).not.toBeNull();
        expect(element.querySelector('[role="alert"]')).toBeNull();
    });

    it("sends the change made in a type's list of items", () => {
        renderEditing();
        openFlowItems();

        labelledBox('Payroll: Edit').click();
        settle();
        clickPrimary();

        expect(expectDryRun().request.body.entity_permission_changes).toEqual([
            { entity_kind: 'flow', entity_id: 2, actions: [ActionCode.Read, ActionCode.Update] },
        ]);
    });

    it("lists the chosen organization's items while the role is created, an existing one with no access even when new items get View", () => {
        renderCreating();
        openFlowItems();

        newItemsBox(0).click();
        settle();

        expect(newItemsBox(0).checked).toBe(true);
        expect(labelledBox('Payroll: View').checked).toBe(false);
        expect(itemRow('Payroll')?.textContent).toContain('No access');
    });

    it('creates the role with its permissions for new items and an item edit in one request, then edits it with its items loaded', () => {
        renderCreating();
        openFlowItems();
        newItemsBox(0).click();
        settle();
        labelledBox('Payroll: Edit').click();
        settle();

        clickPrimary();
        const create = http.expectOne(ROLES_URL);
        expect(create.request.body).toEqual({
            org_id: ORG_A.id,
            name: 'Forecasters',
            description: null,
            permissions: [{ resource_type: ResourceCode.Flows, actions: [ActionCode.Read] }],
            keep_existing_item_actions: true,
            entity_permission_changes: [
                { entity_kind: 'flow', entity_id: 2, actions: [ActionCode.Read, ActionCode.Update] },
            ],
        });
        create.flush(role());
        settle();

        expect(element.querySelector('h2.dialog-shell__title')?.textContent?.trim()).toBe('Edit role in Org A');
        answerItemLoad();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('keeps an open type open with its items after Create, when the created role loads its items', () => {
        renderCreating();
        openFlowItems();

        clickPrimary();
        http.expectOne(ROLES_URL).flush(role());
        settle();
        answerItemLoad();

        const expand = element.querySelector<HTMLButtonElement>(
            `[data-resource-code="${ResourceCode.Flows}"] .expand-button`
        )!;
        expect(expand.getAttribute('aria-expanded')).toBe('true');
        expect(itemRow('Billing')).toBeDefined();
    });

    it("drops the item edits and keeps the permissions for new items when the organization changes, and lists the new one's items", () => {
        renderCreating();
        openFlowItems();
        newItemsBox(0).click();
        settle();
        labelledBox('Payroll: Edit').click();
        settle();

        chooseOrganization(ORG_B.id);
        answerOrganizationItemLoad(ORG_B.id, [flowRow(5, 'Refunds', 'default_actions', [])]);
        clickPrimary();

        const body = http.expectOne(ROLES_URL).request.body;
        expect({
            orgId: body.org_id,
            permissions: body.permissions,
            items: body.entity_permission_changes,
        }).toEqual({
            orgId: ORG_B.id,
            permissions: [{ resource_type: ResourceCode.Flows, actions: [ActionCode.Read] }],
            items: undefined,
        });
    });

    it("sends nothing of a Reset all still loading when the organization changes, and resets none of the new one's items", () => {
        renderCreating();
        toggleItems(ResourceCode.Flows);
        // Payroll is on the first page of more than one.
        http.expectOne(
            (candidate) => candidate.url === ORGANIZATION_ITEMS_URL && candidate.params.get('entity_kind') === 'flow'
        ).flush({
            count: 2,
            next: `${ORGANIZATION_ITEMS_URL}?page=2`,
            previous: null,
            results: [flowRow(2, 'Payroll', 'default_actions', [])],
            own_rule_summary: NO_RULES,
        });
        settle();
        newItemsBox(0).click();
        settle();
        labelledBox('Payroll: Edit').click();
        settle();

        resetAllButton().click();
        settle();
        const isResetAllPage = (candidate: { params: { get(name: string): string | null } }): boolean =>
            candidate.params.get('page_size') === '200';
        http.expectOne(isResetAllPage).flush({
            count: 2,
            next: `${ORGANIZATION_ITEMS_URL}?page=2`,
            previous: null,
            results: [flowRow(2, 'Payroll', 'default_actions', [])],
            own_rule_summary: NO_RULES,
        });
        const pendingPage = http.expectOne(isResetAllPage);
        expect(pendingPage.request.params.get('org_id')).toBe(String(ORG_A.id));

        chooseOrganization(ORG_B.id);
        answerOrganizationItemLoad(ORG_B.id, [flowRow(5, 'Refunds', 'default_actions', [])]);
        const lastPage = { count: 3, next: null, previous: null, own_rule_summary: null };
        if (!pendingPage.cancelled)
            pendingPage.flush({ ...lastPage, next: `${ORGANIZATION_ITEMS_URL}?page=3`, results: [] });
        settle();
        // A later page of the old Reset all, if one is asked for, is answered as the last one.
        const laterPages = http.match(isResetAllPage);
        laterPages.forEach((request) => request.flush({ ...lastPage, results: [] }));
        settle();
        clickPrimary();

        const body = http.expectOne(ROLES_URL).request.body;
        expect({
            laterPagesOrgIds: laterPages.map((request) => request.request.params.get('org_id')),
            orgId: body.org_id,
            items: body.entity_permission_changes,
        }).toEqual({ laterPagesOrgIds: [], orgId: ORG_B.id, items: undefined });
    });

    describe('reloading a type each time it is expanded', () => {
        it('lists a flow created meanwhile and drops one deleted meanwhile, and keeps every unsaved item edit', () => {
            renderEditing();
            openFlowItems();
            labelledBox('Payroll: Edit').click();
            settle();
            labelledBox('Billing: Edit').click();
            settle();
            toggleItems(ResourceCode.Flows);

            // Meanwhile Billing was deleted and Forecast created.
            flowsOnServer = {
                rows: [FLOWS[1], flowRow(3, 'Forecast', 'default_actions', [ActionCode.Read])],
                summary: NO_RULES,
            };
            openFlowItems();

            expect({
                listed: ['Billing', 'Payroll', 'Forecast'].filter((name) => itemRow(name) !== undefined),
                payrollEdit: labelledBox('Payroll: Edit').checked,
            }).toEqual({ listed: ['Payroll', 'Forecast'], payrollEdit: true });

            clickPrimary();
            const changes = [...expectDryRun().request.body.entity_permission_changes].sort(
                (first, second) => first.entity_id - second.entity_id
            );
            // Billing's edit is still sent: the save refuses it as not found.
            expect(changes).toEqual([
                { entity_kind: 'flow', entity_id: 1, actions: [ActionCode.Read] },
                { entity_kind: 'flow', entity_id: 2, actions: [ActionCode.Read, ActionCode.Update] },
            ]);
        });

        it('stops counting a flow with its own rule once a reload finds it deleted', () => {
            renderEditing();
            openFlowItems();
            toggleItems(ResourceCode.Flows);

            // Meanwhile Billing, the one flow with its own rule (View and Edit), was deleted.
            flowsOnServer = { rows: [FLOWS[1]], summary: NO_RULES };
            openFlowItems();

            // Edit: neither the permissions for new items nor Payroll hold it.
            const flowsEdit = cellBox(ResourceCode.Flows, 1);
            expect({
                edit: [flowsEdit.checked, flowsEdit.indeterminate],
                resetAllDisabled: resetAllButton().disabled,
            }).toEqual({ edit: [false, false], resetAllDisabled: true });
        });

        it('asks for the root folder of files again, so a folder created meanwhile is listed', () => {
            renderEditing();
            openFileItems([]);
            toggleItems(ResourceCode.Files);

            openFileItems([fileFolder(20, 'plans/')]);

            expect(element.querySelector('button[aria-label="Open plans"]')).not.toBeNull();
        });
    });
});
