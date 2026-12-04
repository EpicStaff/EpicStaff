import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import {
    ActionCode,
    CatalogResourceType,
    CatalogResponse,
    EntityKind,
    GetRoleResponse,
    ResourceCode,
    RoleAccessChangeSummary,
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
import { EMPTY, Observable, of, Subject, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import { RolesService } from '../../services/admin/roles.service';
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
    let dialogRef: { close: Mock; keydownEvents: typeof EMPTY };
    let rolesService: {
        createRole: Mock<() => Observable<GetRoleResponse>>;
        updateRole: Mock<
            (
                id: number,
                dto: unknown,
                options?: { dryRun: true }
            ) => Observable<GetRoleResponse | RoleAccessChangeSummary>
        >;
    };
    let extension: ReturnType<typeof createExtension>;
    let toast: { success: Mock; error: Mock };
    let http: HttpTestingController;

    function render(data: CreateRoleDialogData): void {
        TestBed.configureTestingModule({
            imports: [CreateRoleDialogComponent],
            providers: [
                // The role's items load from the API; `settle` answers that there are none.
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
                { provide: Dialog, useValue: { open: vi.fn() } },
                {
                    provide: PermissionsService,
                    useValue: {
                        catalog: signal(CATALOG),
                        loadCatalog: () => of(CATALOG),
                        isSuperadmin: false,
                        // The actor may view and create flows in Org A, not edit them.
                        canInOrg: (_orgId: number, _resource: ResourceCode, action: ActionCode) =>
                            action !== ActionCode.Update,
                        orgsWith: () => [ORG_A],
                    },
                },
                { provide: RolesService, useValue: rolesService },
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
        element.querySelector<HTMLButtonElement>('.header app-button[type="primary"] button')!.click();
        settle();
    }

    function title(): string | undefined {
        return element.querySelector('.header .title')?.textContent?.trim();
    }

    function headerButton(text: string): HTMLButtonElement {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('.header button')).find(
            (button) => button.textContent?.trim() === text
        )!;
    }

    function ticked(code: string): boolean[] {
        return [0, 2].map((column) => cellBox(code, column)!.checked);
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = { close: vi.fn(), keydownEvents: EMPTY };
        rolesService = {
            createRole: vi.fn(() => of(role())),
            // A dry run answers with no summary lines, so a save goes through without asking.
            updateRole: vi.fn((id: number, _dto: unknown, options?: { dryRun: true }) =>
                options?.dryRun ? of({ changed: true, summary: [] }) : of(role({ id }))
            ),
        };
        extension = createExtension();
        toast = { success: vi.fn(), error: vi.fn() };
    });

    afterEach(() => vi.unstubAllGlobals());

    it("merges the extension's rows as their own group after the catalog groups", () => {
        render({ preselectedOrgId: ORG_A.id });

        const groups = Array.from(element.querySelectorAll<HTMLElement>('.group')).map((group) => ({
            key: group.dataset['groupKey'],
            name: group.querySelector('.group-name')?.textContent?.trim(),
        }));
        expect(groups).toEqual([
            { key: 'workspace', name: 'Organization Resources' },
            { key: 'plugins', name: 'Plugins' },
        ]);
        expect(extension.rowsForOrg).toHaveBeenCalledWith(ORG_A.id);
        // A cell only for the row's own actions; the Create column shows a dash.
        expect(cellBox(WEATHER_ROW.code, 0)).not.toBeNull();
        expect(cells(WEATHER_ROW.code)[1].textContent?.trim()).toBe('—');
        expect(cellBox(WEATHER_ROW.code, 2)).not.toBeNull();
    });

    it("disables the cells outside the actor's ceiling and shows each action's description as the tooltip", () => {
        render({ preselectedOrgId: ORG_A.id });

        expect(cellBox(WEATHER_ROW.code, 0)!.disabled).toBe(false);
        expect(cellBox(WEATHER_ROW.code, 2)!.disabled).toBe(true);
        const tooltips = fixture.debugElement
            .queryAll(By.css(`[data-resource-code="${WEATHER_ROW.code}"] .action-cell:not(.auto-grant-cell)`))
            .map((cell) => cell.injector.get(MatTooltip).message);
        expect(tooltips).toEqual(['Open Weather.', '', 'Change places.']);
    });

    it('creates the role first, without the extension cells, then saves the extension rows and stays on the new role', () => {
        render({ preselectedOrgId: ORG_A.id });
        fixture.componentInstance.form.controls.name.setValue('Forecasters');
        cellBox(WEATHER_ROW.code, 0)!.click();
        settle();

        clickPrimary();

        expect(rolesService.createRole).toHaveBeenCalledWith({
            org_id: ORG_A.id,
            name: 'Forecasters',
            description: null,
            permissions: [],
        });
        expect(extension.saveRole).toHaveBeenCalledWith(7, [{ code: WEATHER_ROW.code, actions: [ActionCode.Read] }]);
        expect(rolesService.createRole.mock.invocationCallOrder[0]).toBeLessThan(
            extension.saveRole.mock.invocationCallOrder[0]
        );
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(title()).toBe('Edit role in Org A');
        expect(toast.success).toHaveBeenCalledWith('Role created');

        fixture.componentInstance.onCancel();

        expect(dialogRef.close).toHaveBeenCalledWith({ action: 'created', role: role() });
    });

    it('switches to editing the created role when its extension rows fail, and saves them on the next Save', () => {
        render({ preselectedOrgId: ORG_A.id });
        fixture.componentInstance.form.controls.name.setValue('Forecasters');
        cellBox(WEATHER_ROW.code, 0)!.click();
        extension.saveRole.mockReturnValueOnce(
            throwError(() => new RolePermissionExtensionError("You can't give plugin permissions you don't have."))
        );
        settle();

        clickPrimary();

        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(title()).toBe('Edit role in Org A');
        expect(element.querySelector('.permission-notice--error')?.textContent).toContain(
            "The role was created, but its Plugins permissions were not. You can't give plugin permissions"
        );
        expect(element.querySelector('.subheader app-select')).toBeNull();

        clickPrimary();

        expect(rolesService.createRole).toHaveBeenCalledTimes(1);
        expect(rolesService.updateRole).toHaveBeenCalledWith(7, {
            name: 'Forecasters',
            description: null,
            permissions: [],
        });
        expect(extension.saveRole).toHaveBeenCalledTimes(2);
        expect(dialogRef.close).toHaveBeenCalledWith({ action: 'created', role: role() });
        // This dialog created the role, even though the second save was an update.
        expect(toast.success).toHaveBeenCalledWith('Role created');
    });

    it('reports the created role when the dialog is cancelled after a failed extension save', () => {
        render({ preselectedOrgId: ORG_A.id });
        fixture.componentInstance.form.controls.name.setValue('Forecasters');
        cellBox(WEATHER_ROW.code, 0)!.click();
        extension.saveRole.mockReturnValueOnce(throwError(() => new RolePermissionExtensionError('Refused.')));
        settle();
        clickPrimary();

        fixture.componentInstance.onCancel();

        expect(dialogRef.close).toHaveBeenCalledWith({ action: 'created', role: role() });
    });

    describe('editing a role', () => {
        it("loads the role's extension rows and skips their save when nothing in them changed", () => {
            render({ role: role() });

            expect(extension.roleState).toHaveBeenCalledWith(7, undefined);
            expect(cellBox(WEATHER_ROW.code, 0)!.checked).toBe(true);

            clickPrimary();

            expect(rolesService.updateRole).toHaveBeenCalledWith(7, {
                name: 'Forecasters',
                description: null,
                permissions: [{ resource_type: ResourceCode.Flows, actions: [ActionCode.Read] }],
            });
            expect(extension.saveRole).not.toHaveBeenCalled();
            expect(dialogRef.close).toHaveBeenCalledWith({ action: 'updated', role: role() });
        });

        it('saves every row of the extension when one of them changed', () => {
            render({ role: role() });

            cellBox(WEATHER_ROW.code, 0)!.click();
            settle();
            clickPrimary();

            expect(extension.saveRole).toHaveBeenCalledWith(7, [{ code: WEATHER_ROW.code, actions: [] }]);
        });

        it('keeps read-only rows untouched by Select All and Clear All', () => {
            extension.roleState.mockReturnValueOnce(
                of({ ...stateWith([{ code: WEATHER_ROW.code, actions: [ActionCode.Read] }]), editable: false })
            );
            render({ role: role() });

            expect(cellBox(WEATHER_ROW.code, 0)!.disabled).toBe(true);
            fixture.componentInstance.onClearAll();
            settle();
            clickPrimary();

            expect(extension.saveRole).not.toHaveBeenCalled();
        });
    });

    it('neither asks nor shows an inactive extension', () => {
        extension.isActive.mockReturnValue(false);
        render({ preselectedOrgId: ORG_A.id });

        expect(extension.rowsForOrg).not.toHaveBeenCalled();
        expect(element.querySelector('[data-group-key="plugins"]')).toBeNull();
    });

    it('shows why the extension rows could not be loaded and saves the role without them', () => {
        extension.rowsForOrg.mockReturnValueOnce(
            throwError(() => new RolePermissionExtensionError("Couldn't load the plugin permissions."))
        );
        render({ preselectedOrgId: ORG_A.id });
        fixture.componentInstance.form.controls.name.setValue('Forecasters');
        settle();

        expect(element.querySelector('.permission-notice--error')?.textContent?.trim()).toBe(
            "Couldn't load the plugin permissions."
        );

        clickPrimary();

        expect(rolesService.createRole).toHaveBeenCalledTimes(1);
        expect(extension.saveRole).not.toHaveBeenCalled();
    });

    it('keeps Save disabled while the extension rows load', () => {
        const rows = new Subject<RolePermissionExtensionRow[]>();
        extension.rowsForOrg.mockReturnValueOnce(rows);
        render({ preselectedOrgId: ORG_A.id });
        fixture.componentInstance.form.controls.name.setValue('Forecasters');
        settle();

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

            cellBox(WEATHER_ROW.code, 2)!.click();
            settle();
            expect(ticked(WEATHER_ROW.code)).toEqual([true, true]);

            cellBox(WEATHER_ROW.code, 0)!.click();
            settle();
            expect(ticked(WEATHER_ROW.code)).toEqual([false, false]);
        });

        it('shows no "related permissions" banner for extension rows', () => {
            extension.rowsForOrg.mockReturnValueOnce(of([FULLY_GRANTABLE]));
            render({ preselectedOrgId: ORG_A.id });

            cellBox(WEATHER_ROW.code, 2)!.click();
            settle();

            expect(element.querySelector('.related-banner.is-open')).toBeNull();
        });

        it('cannot tick an action whose required action is outside the ceiling and not held', () => {
            extension.rowsForOrg.mockReturnValueOnce(of([{ ...WEATHER_ROW, grantable: [ActionCode.Update] }]));
            render({ preselectedOrgId: ORG_A.id });

            expect(cellBox(WEATHER_ROW.code, 0)!.disabled).toBe(true);
            expect(cellBox(WEATHER_ROW.code, 2)!.disabled).toBe(true);
        });
    });

    describe('cells outside the ceiling', () => {
        /** The role holds View and Edit on Weather; the actor may grant View only. */
        function renderHoldingEdit(): void {
            extension.roleState.mockReturnValueOnce(
                of(stateWith([{ code: WEATHER_ROW.code, actions: [ActionCode.Read, ActionCode.Update] }]))
            );
            render({ role: role() });
        }

        it('keeps View, which the held Edit requires, ticked and disabled', () => {
            renderHoldingEdit();

            expect(ticked(WEATHER_ROW.code)).toEqual([true, true]);
            expect(cellBox(WEATHER_ROW.code, 0)!.disabled).toBe(true);
            expect(cellBox(WEATHER_ROW.code, 2)!.disabled).toBe(true);
        });

        it('are left as they are by Clear All and Select All, so nothing is saved for them', () => {
            renderHoldingEdit();

            fixture.componentInstance.onClearAll();
            settle();
            expect(ticked(WEATHER_ROW.code)).toEqual([true, true]);
            fixture.componentInstance.onSelectAll();
            settle();
            expect(ticked(WEATHER_ROW.code)).toEqual([true, true]);

            clickPrimary();

            expect(extension.saveRole).not.toHaveBeenCalled();
        });
    });
});

const ROLES_URL = 'http://api/admin/roles/';
const ITEMS_URL = `${ROLES_URL}7/entity-permissions/`;
const FLAT_KINDS: EntityKind[] = ['flow', 'agent', 'python_tool', 'mcp_tool', 'knowledge_source', 'secret'];

function catalogType(code: ResourceCode, label: string, actions: ActionCode[]): CatalogResourceType {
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
        },
    };
}

/** Columns View, Edit, Export; flows and files have rules on single items. */
const RULES_CATALOG: CatalogResponse = {
    actions: [
        { code: ActionCode.Read, label: 'View', bit: 1 },
        { code: ActionCode.Update, label: 'Edit', bit: 4 },
        { code: ActionCode.Export, label: 'Export', bit: 16 },
        { code: ActionCode.Create, label: 'Create', bit: 2 },
    ],
    resource_types: [
        catalogType(ResourceCode.Flows, 'Flows', [ActionCode.Read, ActionCode.Update, ActionCode.Export]),
        catalogType(ResourceCode.Files, 'Files', [ActionCode.Read, ActionCode.Update, ActionCode.Create]),
    ],
};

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

/** Billing holds Edit by its own rule, Payroll follows the Default Actions (View), Reports holds View by its own. */
const FLOWS: RoleEntityPermissionRow[] = [
    flowRow(1, 'Billing', 'own', [ActionCode.Read, ActionCode.Update]),
    flowRow(2, 'Payroll', 'default_actions', [ActionCode.Read]),
    flowRow(3, 'Reports', 'own', [ActionCode.Read]),
];

const HR_FOLDER: RoleFileEntityPermissionRow = {
    entity_id: 50,
    name: 'hr',
    source: 'default_actions',
    actions: [],
    editable_actions: [ActionCode.Read, ActionCode.Update],
    path: 'hr/',
    item_type: 'folder',
    inherited_from: null,
    items_inside_differ: true,
    own_rules_inside: 1,
};

describe('CreateRoleDialogComponent rules on single items', () => {
    let fixture: ComponentFixture<CreateRoleDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: { close: Mock; keydownEvents: typeof EMPTY };
    let toast: { success: Mock; error: Mock };

    /** The role holds View on flows by its Default Actions. */
    const EDITED_ROLE = role();

    function render(data: CreateRoleDialogData): void {
        TestBed.configureTestingModule({
            imports: [CreateRoleDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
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
                        orgsWith: () => [ORG_A],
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

    /** Answers the one load of the role's items: every flat kind (flows given), and the files root. */
    function answerItemLoad(flows: RoleEntityPermissionRow[] = FLOWS, files: RoleFileEntityPermissionRow[] = []): void {
        for (const kind of FLAT_KINDS) {
            const request = http.expectOne(
                (candidate) => candidate.url === ITEMS_URL && candidate.params.get('entity_kind') === kind
            );
            expect(request.request.params.get('page_size')).toBe('200');
            request.flush({ count: 0, next: null, previous: null, results: kind === 'flow' ? flows : [] });
        }
        http.expectOne((candidate) => candidate.url === `${ITEMS_URL}files/`).flush({ results: files });
        settle();
    }

    function renderEditing(files: RoleFileEntityPermissionRow[] = []): void {
        render({ role: EDITED_ROLE });
        answerItemLoad(FLOWS, files);
    }

    /** View, Edit, Export of a row. */
    function cellBox(code: string, column: number): HTMLInputElement {
        return element
            .querySelectorAll<HTMLElement>(`[data-resource-code="${code}"] .action-cell`)
            [column].querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    }

    function primaryButton(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('.header app-button[type="primary"] button')!;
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
        dialogRef = { close: vi.fn(), keydownEvents: EMPTY };
        toast = { success: vi.fn(), error: vi.fn() };
    });

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    it('shows per type whether all, some or none of the items hold an action, files by the folders inside', () => {
        renderEditing([HR_FOLDER]);

        const flowCells = [0, 1, 2].map((column) => cellBox(ResourceCode.Flows, column));
        expect(flowCells.map((box) => [box.checked, box.indeterminate])).toEqual([
            [true, false],
            [false, true],
            [false, false],
        ]);
        expect(cellBox(ResourceCode.Files, 0).indeterminate).toBe(true);
    });

    const EVERY_FLOW_ACTION = { entity_kind: 'flow', actions: [ActionCode.Read, ActionCode.Update, ActionCode.Export] };
    const EVERY_FILE_ACTION = {
        entity_kind: 'file',
        actions: [ActionCode.Read, ActionCode.Update, ActionCode.Create],
    };

    it.each([
        { unticked: 'the Edit cell', box: 1, removed: [{ entity_kind: 'flow', actions: [ActionCode.Update] }] },
        {
            unticked: 'the View cell',
            box: 0,
            removed: [{ entity_kind: 'flow', actions: [ActionCode.Read, ActionCode.Update] }],
        },
        { unticked: 'the Flows row', box: 'All Flows permissions', removed: [EVERY_FLOW_ACTION] },
        {
            unticked: 'the group',
            box: 'All Organization Resources permissions',
            removed: [EVERY_FLOW_ACTION, EVERY_FILE_ACTION],
        },
        { unticked: 'Clear all', box: null, removed: [EVERY_FLOW_ACTION, EVERY_FILE_ACTION] },
    ])(
        'unticking $unticked takes the actions off every item: off the loaded ones at once, off all on save',
        ({ box, removed }) => {
            renderEditing();

            if (typeof box === 'number') cellBox(ResourceCode.Flows, box).click();
            else if (box) element.querySelector<HTMLInputElement>(`input[aria-label="${box}"]`)!.click();
            else
                Array.from(element.querySelectorAll<HTMLButtonElement>('app-permissions-table button'))
                    .find((button) => button.textContent?.trim() === 'Clear all')!
                    .click();
            settle();

            // Billing's own Edit is gone from the list: no flow holds Edit any more.
            const edit = cellBox(ResourceCode.Flows, 1);
            expect([edit.checked, edit.indeterminate]).toEqual([false, false]);
            clickPrimary();
            const body = expectDryRun().request.body;
            expect(body.remove_actions_everywhere).toEqual(removed);
            // The loaded items' rules lose only what the removal takes, so they are not named one by one.
            expect(body.entity_permission_changes).toBeUndefined();
        }
    );

    it('ticking an action again after unticking it everywhere calls the removal off and only adds it to the Default Actions', () => {
        renderEditing();

        cellBox(ResourceCode.Flows, 1).click();
        settle();
        cellBox(ResourceCode.Flows, 1).click();
        settle();

        // Billing holds Edit again; Reports keeps its own rule without it.
        expect(cellBox(ResourceCode.Flows, 1).indeterminate).toBe(true);
        clickPrimary();
        expect(expectDryRun().request.body).toEqual({
            name: 'Forecasters',
            description: null,
            permissions: [{ resource_type: ResourceCode.Flows, actions: [ActionCode.Read, ActionCode.Update] }],
        });
    });

    it('unticking View on files keeps Create, which a folder holds without View (a drop box)', () => {
        const filesDefaults = [ActionCode.Read, ActionCode.Update, ActionCode.Create];
        render({
            role: role({
                permissions: [
                    { resource_type: ResourceCode.Flows, actions: [ActionCode.Read] },
                    { resource_type: ResourceCode.Files, actions: filesDefaults },
                ],
            }),
        });
        answerItemLoad();

        cellBox(ResourceCode.Files, 0).click();
        settle();
        clickPrimary();

        const body = expectDryRun().request.body;
        expect(body.remove_actions_everywhere).toEqual([
            { entity_kind: 'file', actions: [ActionCode.Read, ActionCode.Update] },
        ]);
        expect(body.permissions).toContainEqual({ resource_type: ResourceCode.Files, actions: [ActionCode.Create] });
    });

    describe('saving', () => {
        /** Ticks Export for every flow (Default Actions), then saves. */
        function changeAndSave(): void {
            renderEditing();
            cellBox(ResourceCode.Flows, 2).click();
            settle();
            clickPrimary();
        }

        it('shows the dry run summary and saves after the confirm', () => {
            changeAndSave();
            expectDryRun().flush({ changed: true, summary: ['Export will be given to 3 flows'] });
            settle();

            expect(document.querySelector('app-role-permissions-save-summary-dialog li')?.textContent?.trim()).toBe(
                'Export will be given to 3 flows'
            );
            summaryButton('Save')!.click();
            settle();
            const save = expectSave();
            expect(save.request.body.permissions).toEqual([
                { resource_type: ResourceCode.Flows, actions: [ActionCode.Read, ActionCode.Export] },
            ]);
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
                {
                    status_code: 403,
                    code: 'permission_escalation_denied',
                    message: 'You cannot grant permissions you do not have in this organization.',
                    denied_entities: [{ entity_type: 'flow', id: 1, name: 'Billing', action: ActionCode.Export }],
                    hidden_denied_count: 2,
                },
                { status: 403, statusText: 'Forbidden' }
            );
            settle();

            expect(element.querySelector('.row-error[role="alert"]')?.textContent).toContain('Flow "Billing"');
            expect(element.querySelector('.permission-notice--error')?.textContent).toContain("2 items you can't see");
            expect(toast.error).not.toHaveBeenCalled();
        });

        it('shows a refused rule on an item under its row, by the item name', () => {
            changeAndSave();
            expectDryRun().flush(
                {
                    status_code: 400,
                    code: 'invalid',
                    message: 'Validation failed',
                    errors: [
                        {
                            field: 'entity_permission_changes',
                            value: { entity_kind: 'flow', entity_id: 1 },
                            reason: 'Edit needs View.',
                        },
                    ],
                },
                { status: 400, statusText: 'Bad Request' }
            );
            settle();

            expect(element.querySelector('.row-error[role="alert"]')?.textContent?.trim()).toBe(
                'Billing: Edit needs View.'
            );
        });
    });

    it("sends the change made in a type's list of items", () => {
        renderEditing();
        element
            .querySelector<HTMLButtonElement>(`[data-resource-code="${ResourceCode.Flows}"] .expand-button`)!
            .click();
        settle();
        http.expectOne(
            (candidate) =>
                candidate.url === ITEMS_URL &&
                candidate.params.get('entity_kind') === 'flow' &&
                candidate.params.get('page') === '1'
        ).flush({ count: 3, next: null, previous: null, results: FLOWS });
        settle();

        element.querySelector<HTMLInputElement>('input[aria-label="Payroll: Edit"]')!.click();
        settle();
        clickPrimary();

        expect(expectDryRun().request.body.entity_permission_changes).toEqual([
            { entity_kind: 'flow', entity_id: 2, actions: [ActionCode.Read, ActionCode.Update] },
        ]);
    });

    it('creates the role with its new-items setting in one request, then edits it with its items loaded', () => {
        render({ preselectedOrgId: ORG_A.id });
        fixture.componentInstance.form.controls.name.setValue('Forecasters');
        element.querySelector<HTMLInputElement>('input[aria-label="Apply Default Actions to new flows"]')!.click();
        settle();

        clickPrimary();
        const create = http.expectOne(ROLES_URL);
        expect(create.request.body).toEqual({
            org_id: ORG_A.id,
            name: 'Forecasters',
            description: null,
            permissions: [{ resource_type: ResourceCode.Flows, actions: [], auto_grant_new_entities: false }],
        });
        create.flush(role({ permissions: [] }));
        settle();

        expect(element.querySelector('.header .title')?.textContent?.trim()).toBe('Edit role in Org A');
        answerItemLoad();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });
});
