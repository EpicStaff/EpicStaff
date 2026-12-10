import { HttpErrorResponse } from '@angular/common/http';

import { RECYCLE_BIN_TAB_BY_KEY } from '../constants/recycle-bin-tabs.constants';
import { RecycleBinItem } from '../models/recycle-bin.model';
import {
    bulkActionErrorMessage,
    emptyRecycleBinConfirmationDialog,
    newFlowRestoreDialog,
    purgeConfirmationMessage,
    purgeSelectedConfirmationDialog,
    restoreResultMessage,
} from './recycle-bin-messages.util';

function binItem(name: string): RecycleBinItem {
    return {
        key: 'flow-1',
        id: 1,
        source: 'flow',
        name,
        displayName: name,
        kind: '',
        deletedAt: new Date(),
        daysLeft: 3,
        details: [],
        contents: [],
        contentsTotal: 0,
        ownerInBin: false,
        ownerId: null,
        hiddenContentsCount: 0,
        contentsCounts: [],
    };
}

/** A flow version in the bin; `flowInBin` when its flow is in the bin too. */
function versionItem(
    id: number,
    flow: { id: number; name: string },
    flowInBin: boolean,
    name = `v${id}`
): RecycleBinItem {
    return {
        ...binItem(name),
        key: `flow_version-${id}`,
        id,
        source: 'flow_version',
        details: [{ label: 'Flow', format: 'text', value: flow.name }],
        ownerInBin: flowInBin,
        ownerId: flow.id,
    };
}

const LEAD_ROUTER = { id: 11, name: 'Lead Router' };
const SYNC = { id: 12, name: 'Sync' };

describe('recycle bin messages', () => {
    it('escapes item names in the HTML message and asks for a typed phrase only to empty the whole bin', () => {
        expect(purgeConfirmationMessage(binItem('<img src=x>'))).toContain('<strong>&lt;img src=x&gt;</strong>');
        const selected = purgeSelectedConfirmationDialog(['a', '<c>']);
        expect(selected.message).toContain('<strong>&lt;c&gt;</strong>');
        expect(selected.verification).toBeUndefined();
        expect(emptyRecycleBinConfirmationDialog([RECYCLE_BIN_TAB_BY_KEY.flows]).verification).toEqual({
            phrase: 'empty-recycle-bin',
        });
    });

    it('leaves a 403 on a bulk action to the forbidden interceptor, but explains other errors', () => {
        expect(bulkActionErrorMessage(new HttpErrorResponse({ status: 403 }), 'restore')).toBeNull();
        expect(bulkActionErrorMessage(new HttpErrorResponse({ status: 500 }), 'restore')).not.toBeNull();
    });

    describe('restoring a version whose flow is in the recycle bin as a new flow', () => {
        it.each<[string, RecycleBinItem[]]>([
            [
                'a surface whose agent is in the bin: only versions become new flows',
                [{ ...binItem('Chat'), source: 'surface', ownerInBin: true }],
            ],
            ['versions whose flows are live', [versionItem(1, LEAD_ROUTER, false), versionItem(2, SYNC, false)]],
        ])('asks nothing for %s', (_case, items) => {
            expect(newFlowRestoreDialog(items)).toBeNull();
        });

        it('escapes the version and flow names it shows in bold', () => {
            const dialog = newFlowRestoreDialog([versionItem(8, { id: 21, name: '<img src=x>' }, true, '<b>v3</b>')]);

            expect(dialog?.message).toContain('<strong>&lt;b&gt;v3&lt;/b&gt;</strong>');
            expect(dialog?.message).toContain('<strong>&lt;img src=x&gt;</strong>');
        });

        it.each<[string, RecycleBinItem[], RegExp]>([
            [
                'one for the versions of one binned flow',
                [versionItem(1, LEAD_ROUTER, true), versionItem(2, LEAD_ROUTER, true), versionItem(3, SYNC, false)],
                /\b1 new flow\b/,
            ],
            [
                'one per binned flow, even when two of those flows share a name',
                [versionItem(1, { id: 21, name: 'Flow A' }, true), versionItem(2, { id: 22, name: 'Flow A' }, true)],
                /\b2 new flows\b/,
            ],
        ])('counts the new flows of a selection: %s', (_case, items, newFlows) => {
            expect(newFlowRestoreDialog(items)?.message).toMatch(newFlows);
        });

        it('counts each flow a bulk restore created once, however many of its versions came back', () => {
            const leadRouter = { id: 42, name: 'Lead Router from v2' };
            const restored = (name: string, createdFlow: { id: number; name: string } | null) => ({
                source: 'flow_version' as const,
                name,
                renamedFrom: null,
                linksRestored: true,
                createdFlow,
            });

            const message = restoreResultMessage({
                restored: [
                    restored('v1', leadRouter),
                    restored('v2', leadRouter),
                    restored('v3', { id: 43, name: 'Digest from v3' }),
                    restored('v4', null),
                ],
                failed: [],
            });

            expect(message).toMatch(/\b2 new flows\b/);
        });
    });
});
