import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, CatalogResponse, EntityKind, EntityRoleAccessRow, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { EntityAccessPanelComponent } from './entity-access-panel.component';

const ROWS: EntityRoleAccessRow[] = [
    {
        role_id: 1,
        role_name: 'Viewer',
        is_built_in: true,
        actions: [ActionCode.Read],
        source: 'built_in_role',
        inherited_from: null,
    },
    {
        role_id: 7,
        role_name: 'Analysts',
        is_built_in: false,
        actions: [ActionCode.Read, ActionCode.Update],
        source: 'default_actions',
        inherited_from: null,
    },
    {
        role_id: 8,
        role_name: 'HR team',
        is_built_in: false,
        actions: [ActionCode.Read, ActionCode.Export],
        source: 'inherited',
        inherited_from: 'hr/payroll',
    },
    {
        role_id: 9,
        role_name: 'Contractors',
        is_built_in: false,
        actions: [],
        source: 'own',
        inherited_from: null,
    },
];

type Permissions = Partial<Record<ResourceCode, ActionCode[]>>;

interface Rendered {
    fixture: ComponentFixture<EntityAccessPanelComponent>;
    host: HTMLElement;
    http: HttpTestingController;
}

function render(
    permissions: Permissions,
    inputs: { entityKind: EntityKind; entityId?: number; path?: string } = { entityKind: 'flow', entityId: 5 }
): Rendered {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            provideRouter([]),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
        ],
    });
    TestBed.inject(PermissionsService).setActivePermissions({
        org_id: 1,
        is_superadmin: false,
        role: null,
        permissions: permissions as Record<ResourceCode, ActionCode[]>,
    });
    const fixture = TestBed.createComponent(EntityAccessPanelComponent);
    for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
    fixture.detectChanges();
    TestBed.tick();
    return { fixture, host: fixture.nativeElement as HTMLElement, http: TestBed.inject(HttpTestingController) };
}

function cellsOf(host: HTMLElement): string[][] {
    return Array.from(host.querySelectorAll('tbody tr')).map((row) =>
        Array.from(row.querySelectorAll('td')).map((cell) => cell.textContent?.trim() ?? '')
    );
}

// The labels the backend catalog gives; "Run" (not the code's "use") proves they are read from it.
const CATALOG: CatalogResponse = {
    actions: [
        { code: ActionCode.Read, label: 'View', bit: 1 },
        { code: ActionCode.Update, label: 'Edit', bit: 4 },
        { code: ActionCode.Export, label: 'Export', bit: 16 },
        { code: ActionCode.Use, label: 'Run', bit: 32 },
    ],
    resource_types: [],
};
const CATALOG_URL = '/api/permissions/catalog/';
const SERVER_ERROR = { status: 500, statusText: 'Server Error' };

/**
 * Answers the catalog (once per test: it is cached), then the report, and renders the result; the resource
 * takes the answer in a microtask.
 */
async function respond(
    { fixture, http }: Rendered,
    url: string,
    body: EntityRoleAccessRow[] | null,
    status = 200,
    catalog: CatalogResponse | 'fails' = CATALOG
): Promise<void> {
    for (const request of http.match(CATALOG_URL).filter((pending) => !pending.cancelled)) {
        if (catalog === 'fails') request.flush(null, SERVER_ERROR);
        else request.flush(catalog);
    }
    http.expectOne(url).flush(body, status === 200 ? { status, statusText: 'OK' } : SERVER_ERROR);
    await fixture.whenStable();
    fixture.detectChanges();
}

const ROLES_READ: Permissions = { [ResourceCode.Roles]: [ActionCode.Read] };
const FLOW_URL = '/api/graphs/5/role-access/';

describe('EntityAccessPanelComponent', () => {
    // The retry button collapses on overflow, measured with a ResizeObserver; jsdom has none.
    beforeEach(() => {
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
    });

    afterEach(() => vi.unstubAllGlobals());

    it('without Read on roles shows nothing and asks the backend nothing', () => {
        const { host, http } = render({ [ResourceCode.Flows]: [ActionCode.Read] });

        expect(host.textContent?.trim()).toBe('');
        http.expectNone(() => true);
        http.verify();
    });

    it('lists every role with its actions and where they come from', async () => {
        const rendered = render(ROLES_READ);

        await respond(rendered, FLOW_URL, ROWS);

        expect(cellsOf(rendered.host)).toEqual([
            ['Viewer', 'View', 'Built-in role', ''],
            ['Analysts', 'View, Edit', 'Default Actions', ''],
            ['HR team', 'View, Export', 'Inherited from hr/payroll', ''],
            ['Contractors', 'No access', 'Own rule', ''],
        ]);
    });

    it.each([
        {
            case: 'labels the actions as the catalog does',
            catalog: CATALOG,
            actions: 'View, Run',
        },
        {
            case: 'shows the action codes when the catalog cannot be loaded',
            catalog: 'fails' as const,
            actions: 'read, use',
        },
    ])('$case', async ({ catalog, actions }) => {
        const rendered = render(ROLES_READ);

        await respond(
            rendered,
            FLOW_URL,
            [{ ...ROWS[2], actions: [ActionCode.Read, ActionCode.Use], inherited_from: null }],
            200,
            catalog
        );

        expect(cellsOf(rendered.host)).toEqual([['HR team', actions, 'Inherited', '']]);
    });

    it('links each custom role, never a built-in one, to its place in the roles list for a user who may edit roles', async () => {
        const rendered = render({ [ResourceCode.Roles]: [ActionCode.Read, ActionCode.Update] });

        await respond(rendered, FLOW_URL, ROWS);

        const links = Array.from(rendered.host.querySelectorAll<HTMLAnchorElement>('tbody a'));
        expect(links.map((link) => [link.textContent?.trim(), link.getAttribute('href')])).toEqual([
            ['Edit in role', '/workspace/roles?search=Analysts'],
            ['Edit in role', '/workspace/roles?search=HR%20team'],
            ['Edit in role', '/workspace/roles?search=Contractors'],
        ]);
    });

    it('asks about a file or folder by its path', async () => {
        const rendered = render(ROLES_READ, { entityKind: 'file', path: 'hr/payroll/q1.pdf' });

        await respond(rendered, '/api/storage/role-access/?path=hr/payroll/q1.pdf', ROWS.slice(0, 1));

        expect(cellsOf(rendered.host)).toEqual([['Viewer', 'View', 'Built-in role', '']]);
    });

    it('shows loading, then the error with a retry that loads the roles again', async () => {
        const rendered = render(ROLES_READ);
        const { fixture, host } = rendered;
        expect(host.textContent).toContain('Loading who has access');

        await respond(rendered, FLOW_URL, null, 500);
        expect(host.querySelector('app-fetch-error-state')?.textContent).toContain("Couldn't load who has access");
        expect(host.querySelector('table')).toBeNull();

        host.querySelector<HTMLElement>('app-fetch-error-state app-button')!.click();
        fixture.detectChanges();
        TestBed.tick();
        await respond(rendered, FLOW_URL, ROWS.slice(0, 1));

        expect(host.querySelector('app-fetch-error-state')).toBeNull();
        expect(cellsOf(host)).toEqual([['Viewer', 'View', 'Built-in role', '']]);
    });
});
