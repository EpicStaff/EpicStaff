import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, CatalogResponse, GetRoleResponse, ResourceCode } from '@shared/models';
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
    let dialogRef: {
        close: Mock;
        disableClose: boolean;
        keydownEvents: Subject<KeyboardEvent>;
        backdropClick: Subject<MouseEvent>;
    };
    let extension: ReturnType<typeof createExtension>;
    let toast: { success: Mock; error: Mock };

    function render(data: CreateRoleDialogData): void {
        TestBed.configureTestingModule({
            imports: [CreateRoleDialogComponent],
            providers: [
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

    function settle(): void {
        fixture.detectChanges();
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

    /** Answers the role request the dialog sent with `response`; returns the body it sent. */
    function flushRoleSave(method: 'POST' | 'PATCH', response: GetRoleResponse = role()): unknown {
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
        dialogRef = {
            close: vi.fn(),
            disableClose: false,
            keydownEvents: new Subject<KeyboardEvent>(),
            backdropClick: new Subject<MouseEvent>(),
        };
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

    it('creates the role first, without the extension cells, then saves the extension rows for the new role', () => {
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

        // An update of the role already created, not a second POST.
        expect(flushRoleSave('PATCH')).toEqual({ name: 'Forecasters', description: null, permissions: [] });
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

        expect(dialogRef.close.mock.calls).toEqual([[{ action: 'created', role: role() }]]);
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

    it("copies a duplicated role's extension cells where the target org has the same rows", () => {
        render({
            duplicateSource: {
                name: 'Forecasters',
                description: null,
                permissions: [`${ResourceCode.Flows}:${ActionCode.Read}`],
                extensionPermissions: ['plugin:weather:read', 'plugin:atlas:read'],
                orgId: ORG_A.id,
            },
        });

        expect(cellBox(WEATHER_ROW.code, 0)!.checked).toBe(true);

        clickPrimary();

        expect(flushRoleSave('POST')).toEqual(
            expect.objectContaining({
                permissions: [{ resource_type: ResourceCode.Flows, actions: [ActionCode.Read] }],
            })
        );
        expect(extension.saveRole).toHaveBeenCalledWith(7, [{ code: WEATHER_ROW.code, actions: [ActionCode.Read] }]);
    });

    it("leaves out a duplicated role's extension cells that are outside the ceiling", () => {
        render({
            duplicateSource: {
                name: 'Forecasters',
                description: null,
                permissions: [],
                extensionPermissions: ['plugin:weather:read', 'plugin:weather:update'],
                orgId: ORG_A.id,
            },
        });

        expect(ticked(WEATHER_ROW.code)).toEqual([true, false]);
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

    it('keeps Duplicate disabled until the extension rows of the role have loaded', () => {
        const state = new Subject<RolePermissionExtensionRoleState>();
        extension.roleState.mockReturnValueOnce(state);
        render({ role: role() });

        expect(headerButton('Duplicate role').disabled).toBe(true);

        state.next(stateWith([{ code: WEATHER_ROW.code, actions: [ActionCode.Read] }]));
        state.complete();
        settle();

        expect(headerButton('Duplicate role').disabled).toBe(false);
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
