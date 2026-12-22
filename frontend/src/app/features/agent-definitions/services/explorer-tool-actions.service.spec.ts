import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ALPHA, TOOL_LABELS } from '../../tools/utils/builtin-tool-labels.testing';
import { ExplorerToolActionsService } from './explorer-tool-actions.service';
import {
    customRows,
    isToolListRequest,
    loadedToolsStore,
    queryOf,
    settle,
    toolListPage,
    toolRow,
    ToolsStoreHarness,
} from './explorer-tools-store.testing';

async function harnessWithFilters(): Promise<{ harness: ToolsStoreHarness; actions: ExplorerToolActionsService }> {
    const harness = await loadedToolsStore(
        customRows(50),
        TOOL_LABELS,
        { count: 60, next: '/api/tool-list/?limit=50&offset=50' },
        [ExplorerToolActionsService, { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } }]
    );
    harness.store.labels.filter.set([String(ALPHA)]);
    harness.pageStore.setSearch('report');
    await settle();
    vi.advanceTimersByTime(250);
    await settle();
    harness.backend
        .match(isToolListRequest)
        .forEach((request) => request.flush(toolListPage(customRows(50), { count: 60 })));
    await settle();
    return { harness, actions: TestBed.inject(ExplorerToolActionsService) };
}

describe('ExplorerToolActionsService "Delete all unused"', () => {
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
    afterEach(() => vi.useRealTimers());

    it('asks the server for every unused tool the current filters match and deletes those that can be', async () => {
        const { harness, actions } = await harnessWithFilters();

        actions.deleteUnused();
        await settle();

        const request = harness.backend.expectOne(isToolListRequest);
        const query = queryOf(request.request);
        expect(query.get('usage')).toBe('unused');
        expect(query.get('limit')).toBe('1000');
        expect(query.get('labels')).toBe(String(ALPHA));
        expect(query.get('search')).toBe('report');
        request.flush(
            toolListPage([
                toolRow('custom', 4, 'Report builder'),
                toolRow('custom', 80, 'Old report tool, not loaded yet'),
                toolRow('mcp', 4, 'Report search'),
                toolRow('custom', 90, 'Report Tool', { built_in: true }),
            ])
        );
        await settle();

        const python = harness.backend.expectOne({ method: 'POST', url: '/api/python-code-tool/bulk-delete/' });
        const mcp = harness.backend.expectOne({ method: 'POST', url: '/api/mcp-tools/bulk-delete/' });
        expect(python.request.body).toEqual({ ids: [4, 80] });
        expect(mcp.request.body).toEqual({ ids: [4] });
    });

    it('says so when more than 1000 tools match', async () => {
        const { harness, actions } = await harnessWithFilters();

        actions.deleteUnused();
        await settle();
        harness.backend.expectOne(isToolListRequest).flush(toolListPage(customRows(1000), { count: 1500 }));
        await settle();

        const toasts = [harness.toast.warning, harness.toast.info, harness.toast.error].flatMap(
            (spy) => spy.mock.calls
        );
        expect(toasts).toHaveLength(1);
    });
});

// Each tool's ⋮ is judged on that tool's own actions; a copy creates a tool, which only the role can allow.
describe('ExplorerToolActionsService tool ⋮', () => {
    const EVERY_ACTION = [ActionCode.Read, ActionCode.Update, ActionCode.Delete, ActionCode.Export];

    /** The ⋮ item ids of each tool, loaded from the tool list, for a role holding the `granted` actions on every resource. */
    async function menuIds(granted: ActionCode[]): Promise<Record<string, string[]>> {
        const role = { can: (_resource: ResourceCode, action: ActionCode): boolean => granted.includes(action) };
        await loadedToolsStore(
            [
                toolRow('custom', 1, 'Parser', { entity_actions_allowed: [ActionCode.Read] }),
                // Shares its id with "Parser".
                toolRow('mcp', 1, 'Slack', { entity_actions_allowed: EVERY_ACTION }),
                toolRow('custom', 2, 'Report'),
                toolRow('custom', 3, 'Web search', { built_in: true, entity_actions_allowed: EVERY_ACTION }),
            ],
            [],
            {},
            [
                ExplorerToolActionsService,
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
                { provide: PermissionsService, useValue: { can: role.can, canAny: () => true } },
            ]
        );
        const actions = TestBed.inject(ExplorerToolActionsService);
        const ids = (kind: 'custom' | 'mcp', id: number) => actions.menuItems(kind, id).map((item) => item.id);
        return {
            parser: ids('custom', 1),
            slack: ids('mcp', 1),
            report: ids('custom', 2),
            webSearch: ids('custom', 3),
        };
    }

    it("offers each tool's own actions to a role with every permission, and a copy of each", async () => {
        expect(await menuIds([ActionCode.Create, ...EVERY_ACTION])).toEqual({
            parser: ['duplicate', 'view_details', 'show_used_places'],
            slack: ['duplicate', 'view_details', 'show_used_places', 'export', 'delete'],
            report: ['duplicate', 'view_details', 'show_used_places', 'export', 'delete'],
            // A built-in tool has no author and cannot be deleted.
            webSearch: ['duplicate', 'show_used_places', 'export'],
        });
    });

    it('offers no copy to a role without Create, and judges a tool loaded without its actions on the role', async () => {
        expect(await menuIds([ActionCode.Read])).toEqual({
            parser: ['view_details', 'show_used_places'],
            slack: ['view_details', 'show_used_places', 'export', 'delete'],
            report: ['view_details', 'show_used_places'],
            webSearch: ['show_used_places', 'export'],
        });
    });
});
