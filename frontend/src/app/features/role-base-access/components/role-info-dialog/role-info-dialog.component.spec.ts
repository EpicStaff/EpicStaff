import { Dialog, DIALOG_DATA } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, CatalogResourceType, CatalogResponse, GetRoleResponse, ResourceCode } from '@shared/models';
import {
    ROLE_PERMISSION_EXTENSIONS,
    RolePermissionExtension,
    RolePermissionExtensionRoleState,
    RolePermissionExtensionRow,
} from '@shared/services';
import { EMPTY, Observable, of } from 'rxjs';
import type { Mock } from 'vitest';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { provideFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { RoleInfoDialogComponent } from './role-info-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const CATALOG: CatalogResponse = {
    actions: [
        { code: ActionCode.Read, label: 'View', bit: 1 },
        { code: ActionCode.Update, label: 'Edit', bit: 4 },
    ],
    // A catalog row neither test role holds: Member hides it, Superadmin shows it fully ticked.
    resource_types: [
        {
            code: ResourceCode.Flows,
            label: 'Flows',
            group: 'core',
            description: '',
            applicable_actions: [ActionCode.Read, ActionCode.Update],
            platform_actions: [],
            entity_actions: [],
            recommended_with: {} as CatalogResourceType['recommended_with'],
        },
    ],
};

function row(code: string, label: string): RolePermissionExtensionRow {
    return {
        code,
        label,
        description: '',
        iconUrl: null,
        actions: [
            { action: ActionCode.Read, description: `Open ${label}.`, requires: [] },
            { action: ActionCode.Update, description: `Change ${label}.`, requires: [ActionCode.Read] },
        ],
        grantable: [],
    };
}

const MEMBER: GetRoleResponse = {
    id: 3,
    name: 'Member',
    description: 'Works in the organization.',
    is_built_in: true,
    scope: 'global',
    org_id: null,
    org: null,
    assigned_count: 4,
    permissions: [],
};

describe('RoleInfoDialogComponent with extension rows', () => {
    let fixture: ComponentFixture<RoleInfoDialogComponent>;
    let element: HTMLElement;
    let roleState: Mock<(roleId: number, orgId?: number) => Observable<RolePermissionExtensionRoleState>>;

    function render(role: GetRoleResponse = MEMBER): void {
        TestBed.overrideProvider(DIALOG_DATA, { useValue: role });
        fixture = TestBed.createComponent(RoleInfoDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // The manifest defaults of a built-in role: Member gets View on Weather, nothing on Atlas.
        roleState = vi.fn(() =>
            of({
                rows: [row('plugin:weather', 'Weather'), row('plugin:atlas', 'Atlas')],
                granted: [
                    { code: 'plugin:weather', actions: [ActionCode.Read] },
                    { code: 'plugin:atlas', actions: [] },
                ],
                editable: false,
            })
        );
        const extension: RolePermissionExtension = {
            groupKey: 'plugins',
            groupLabel: 'Plugins',
            groupIconClass: 'ti ti-puzzle',
            isActive: () => true,
            rowsForOrg: () => of([]),
            roleState,
            saveRole: () => EMPTY,
        };
        TestBed.configureTestingModule({
            imports: [RoleInfoDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
                // No active organization: a built-in role then shows no items.
                { provide: ActiveOrgService, useValue: { activeOrgId: signal(null) } },
                provideFakeDialogRef(),
                { provide: DIALOG_DATA, useValue: MEMBER },
                { provide: Dialog, useValue: { open: vi.fn() } },
                {
                    provide: PermissionsService,
                    useValue: {
                        catalog: signal(CATALOG),
                        loadCatalog: () => of(CATALOG),
                        isSuperadmin: false,
                        orgsWith: () => [{ id: 1, name: 'Org A' }],
                    },
                },
                { provide: ROLE_PERMISSION_EXTENSIONS, useValue: [extension] },
            ],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    it('shows the rows the role holds read-only, with only the actions it holds', () => {
        render();

        const weatherBoxes = Array.from(
            element.querySelectorAll<HTMLInputElement>('[data-resource-code="plugin:weather"] input[type="checkbox"]')
        );

        expect(weatherBoxes).toHaveLength(1);
        expect(weatherBoxes[0].checked).toBe(true);
        expect(weatherBoxes[0].disabled).toBe(true);
        // A row the role holds nothing on is left out, as for catalog rows.
        expect(element.querySelector('[data-resource-code="plugin:atlas"]')).toBeNull();
        expect(element.querySelector('[data-resource-code="flows"]')).toBeNull();
        // Read-only: no bulk controls.
        expect(element.querySelector('[data-group-key="plugins"] .resource-row.bulk')).toBeNull();
    });

    it("shows a custom role's table only once the first loads of its items have answered", () => {
        render({
            ...MEMBER,
            id: 9,
            name: 'Forecasters',
            is_built_in: false,
            scope: 'org',
            org_id: 1,
            org: { id: 1, name: 'Org A' },
        });
        const loadingLine = (): Element | null => element.querySelector('[role="status"]');
        expect(loadingLine()?.textContent).toContain('Loading items');
        expect(element.querySelector('app-permissions-table')).toBeNull();

        const http = TestBed.inject(HttpTestingController);
        for (const request of http.match((candidate) => candidate.url.includes('/entity-permissions/'))) {
            request.flush({
                count: 0,
                next: null,
                previous: null,
                results: [],
                own_rule_summary: {
                    rules: 0,
                    rules_with_action: {},
                    rules_without_action: {},
                    has_items_without_rule: true,
                },
                more_matches: false,
            });
        }
        fixture.detectChanges();

        expect(loadingLine()).toBeNull();
        expect(element.querySelector('app-permissions-table')).not.toBeNull();
        http.verify();
    });

    it('shows the built-in Superadmin role with every catalog permission, but only the extension actions it holds', () => {
        render({ ...MEMBER, id: 1, name: 'Superadmin', description: 'Administrators.' });

        const boxes = (code: string): HTMLInputElement[] =>
            Array.from(
                element.querySelectorAll<HTMLInputElement>(`[data-resource-code="${code}"] input[type="checkbox"]`)
            );
        expect(boxes('flows').map((box) => box.checked && box.disabled)).toEqual([true, true]);
        expect(boxes('plugin:weather').map((box) => box.checked)).toEqual([true]);
        expect(element.querySelector('[data-resource-code="plugin:atlas"]')).toBeNull();
    });
});
