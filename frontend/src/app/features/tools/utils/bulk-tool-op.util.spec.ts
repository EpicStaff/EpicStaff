import { DestroyRef, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { of } from 'rxjs';

import { ToastService } from '../../../services/notifications';
import { GetBulkToolUsageItem } from '../models/tool-config.model';
import { ToolsViewStorageService } from '../services/tools-view-storage.service';
import {
    buildSingleDeleteWithUsageDialog,
    buildUnusedDeleteDialog,
    runBulkDeleteWithConfirm,
    runDeleteUnused,
} from './bulk-tool-op.util';

const toast = (): ToastService => ({ success: vi.fn(), error: vi.fn() }) as unknown as ToastService;
const confirmYes = { confirm: () => of(true) } as unknown as ConfirmationDialogService;
const viewState = { clearSelection: () => undefined } as unknown as ToolsViewStorageService;

describe('tool delete dialogs', () => {
    it('escapes the tool name in the confirmation HTML', () => {
        expect(buildSingleDeleteWithUsageDialog('<i>t</i>', 1, 0, 0, 7).message).toContain('&lt;i&gt;t&lt;/i&gt;');
    });
});

describe('runBulkDeleteWithConfirm', () => {
    it('removes the deleted tools from the list once confirmed', () => {
        const allTools = signal([{ id: 1 }, { id: 2 }, { id: 3 }]);

        runBulkDeleteWithConfirm([1, 2], {
            destroyRef: TestBed.inject(DestroyRef),
            toast: toast(),
            confirmation: confirmYes,
            viewState,
            allTools,
            bulkDelete: () => of({ deleted: 2, ids: [1, 2] }),
            dialogData: buildUnusedDeleteDialog(2, 'MCP tool', 'MCP tools', 7),
            entityLabel: 'MCP tool',
            entityLabelPlural: 'MCP tools',
            scopeLabel: 'selected',
        });

        expect(allTools().map((tool) => tool.id)).toEqual([3]);
    });
});

describe('runDeleteUnused', () => {
    function usageItem(id: number, counts: Partial<GetBulkToolUsageItem> = {}): GetBulkToolUsageItem {
        return {
            id,
            agent_surface_count: 0,
            shared_surface_count: 0,
            inline_surface_count: 0,
            is_built_in: false,
            ...counts,
        };
    }

    it.each([
        [
            'deletes only custom tools with no usage on any surface',
            [
                usageItem(1),
                usageItem(2, { agent_surface_count: 1 }),
                usageItem(3, { shared_surface_count: 1 }),
                usageItem(4, { inline_surface_count: 1 }),
                usageItem(5, { is_built_in: true }),
            ],
            [[1]],
            [2, 3, 4, 5],
        ],
        ['deletes nothing when every tool is used', [usageItem(2, { agent_surface_count: 3 })], [], [1, 2, 3, 4, 5]],
    ])('%s', (_name, usage, expectedDeletes, expectedRemaining) => {
        const deletedIds: number[][] = [];
        const allTools = signal([{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }, { id: 5 }]);

        runDeleteUnused(
            usage.map((item) => item.id),
            {
                destroyRef: TestBed.inject(DestroyRef),
                toast: toast(),
                confirmation: confirmYes,
                viewState,
                allTools,
                getBulkUsage: () => of(usage),
                bulkDelete: (ids: number[]) => {
                    deletedIds.push(ids);
                    return of({ deleted: ids.length, ids });
                },
                entityLabel: 'MCP tool',
                entityLabelPlural: 'MCP tools',
                retentionDays: 7,
            }
        );

        expect(deletedIds).toEqual(expectedDeletes);
        expect(allTools().map((tool) => tool.id)).toEqual(expectedRemaining);
    });
});
