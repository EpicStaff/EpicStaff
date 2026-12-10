import { HttpErrorResponse } from '@angular/common/http';

import { RECYCLE_BIN_TAB_BY_KEY } from '../constants/recycle-bin-tabs.constants';
import { RecycleBinItem } from '../models/recycle-bin.model';
import {
    bulkActionErrorMessage,
    emptyRecycleBinConfirmationDialog,
    failedItemsMessage,
    leftInBinMessage,
    newFlowRestoreDialog,
    purgeConfirmationDialog,
    purgeConfirmationMessage,
    purgeResultMessage,
    purgeSelectedConfirmationDialog,
    recycleBinActionErrorMessage,
    restoreResultMessage,
    restoreSuccessMessage,
} from './recycle-bin-messages.util';

function httpError(status: number, body: unknown = null): HttpErrorResponse {
    return new HttpErrorResponse({ status, error: body });
}

function binItem(source: RecycleBinItem['source'], name: string): RecycleBinItem {
    return {
        key: `${source}-1`,
        id: 1,
        source,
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
function versionItem(id: number, flow: { id: number; name: string }, flowInBin: boolean): RecycleBinItem {
    return {
        ...binItem('flow_version', `v${id}`),
        key: `flow_version-${id}`,
        id,
        details: [{ label: 'Flow', format: 'text', value: flow.name }],
        ownerInBin: flowInBin,
        ownerId: flow.id,
    };
}

const LEAD_ROUTER = { id: 11, name: 'Lead Router' };
const SYNC = { id: 12, name: 'Sync' };
const REPORT = { id: 13, name: 'Report' };

describe('recycle bin messages', () => {
    it('says an item was restored, without its links', () => {
        expect(
            restoreSuccessMessage({
                source: 'flow',
                name: 'Report',
                renamedFrom: null,
                linksRestored: false,
                createdFlow: null,
            })
        ).toBe(`"Report" restored. Links from other items, if any, aren't restored.`);
    });

    it('says the items come back connected when the backend restored their links', () => {
        expect(
            restoreSuccessMessage({
                source: 'secret',
                name: 'API_KEY',
                renamedFrom: null,
                linksRestored: true,
                createdFlow: null,
            })
        ).toBe(`"API_KEY" restored. Everything that used it is connected again.`);
        expect(
            restoreResultMessage({
                restored: [
                    {
                        source: 'webhook_trigger',
                        name: 'orders',
                        renamedFrom: null,
                        linksRestored: true,
                        createdFlow: null,
                    },
                    {
                        source: 'webhook_trigger',
                        name: 'calls',
                        renamedFrom: null,
                        linksRestored: true,
                        createdFlow: null,
                    },
                ],
                failed: [],
            })
        ).toBe(`2 restored. Everything that used them is connected again.`);
    });

    it('says the links are not restored when any item came back without them', () => {
        expect(
            restoreResultMessage({
                restored: [
                    { source: 'secret', name: 'API_KEY', renamedFrom: null, linksRestored: true, createdFlow: null },
                    { source: 'flow', name: 'Report', renamedFrom: null, linksRestored: false, createdFlow: null },
                ],
                failed: [],
            })
        ).toBe(`2 restored. Links from other items, if any, aren't restored.`);
    });

    it('names the new name when the restore had to rename', () => {
        expect(
            restoreSuccessMessage({
                source: 'flow',
                name: 'Report #2',
                renamedFrom: 'Report',
                linksRestored: false,
                createdFlow: null,
            })
        ).toBe(
            `"Report" restored as "Report #2", because that name was taken. Links from other items, if any, aren't restored.`
        );
    });

    it('tells tools to use the new name when a restore renames a secret', () => {
        expect(
            restoreSuccessMessage({
                source: 'secret',
                name: 'OPENAI_KEY #2',
                renamedFrom: 'OPENAI_KEY',
                linksRestored: true,
                createdFlow: null,
            })
        ).toBe(`Update tools that read the old name. It's now "OPENAI_KEY #2".`);
        expect(
            restoreResultMessage({
                restored: [
                    {
                        source: 'secret',
                        name: 'OPENAI_KEY #2',
                        renamedFrom: 'OPENAI_KEY',
                        linksRestored: true,
                        createdFlow: null,
                    },
                    { source: 'secret', name: 'API_KEY', renamedFrom: null, linksRestored: true, createdFlow: null },
                ],
                failed: [],
            })
        ).toBe(
            `2 restored. Update tools that read the old name: OPENAI_KEY → OPENAI_KEY #2. ` +
                `Everything that used them is connected again.`
        );
    });

    it('explains a 404 as an item already gone from the bin', () => {
        expect(recycleBinActionErrorMessage(httpError(404), 'restore', 'Report')).toBe(
            'This item is no longer in the recycle bin.'
        );
    });

    it('leaves a 403 to the forbidden interceptor', () => {
        expect(recycleBinActionErrorMessage(httpError(403), 'delete', 'Report')).toBeNull();
    });

    it('falls back to a retry hint for anything else', () => {
        expect(recycleBinActionErrorMessage(httpError(500), 'delete', 'Report')).toBe(
            `Couldn't delete "Report". Please try again.`
        );
    });

    it('escapes the name in the purge confirmation', () => {
        expect(purgeConfirmationMessage(binItem('flow', '<img src=x>'))).toBe(
            `<strong>&lt;img src=x&gt;</strong> will be deleted for good. You can't undo this.`
        );
    });

    it('warns that purging a folder takes what was deleted with it', () => {
        expect(purgeConfirmationMessage(binItem('storage', 'docs/'))).toContain(
            'Everything that was deleted with it goes too.'
        );
    });

    it('builds a plain permanent-delete dialog, with no phrase to type', () => {
        const dialog = purgeConfirmationDialog(binItem('flow', 'Report'));
        expect(dialog.verification).toBeUndefined();
        expect(dialog.type).toBe('danger');
        expect(dialog.message).toBe(`<strong>Report</strong> will be deleted for good. You can't undo this.`);
    });

    it('keeps the full path of a storage item in the body', () => {
        const dialog = purgeConfirmationDialog(binItem('storage', 'docs/reports/a.txt'));
        expect(dialog.message).toContain('<strong>docs/reports/a.txt</strong>');
    });

    describe('restoring a version whose flow is in the recycle bin', () => {
        it('asks nothing for a surface whose agent is in the bin: only versions become new flows', () => {
            expect(newFlowRestoreDialog([{ ...binItem('surface', 'Chat'), ownerInBin: true }])).toBeNull();
        });

        it('says when one version of several belongs to a binned flow', () => {
            const dialog = newFlowRestoreDialog([
                versionItem(1, LEAD_ROUTER, true),
                versionItem(2, SYNC, false),
                versionItem(3, SYNC, false),
                versionItem(4, REPORT, false),
                versionItem(5, REPORT, false),
            ]);
            expect(dialog?.message).toBe(
                '1 of 5 versions belongs to a flow in the recycle bin. 1 new flow will be created.'
            );
        });

        it('offers to create one flow when the selected versions share one binned flow', () => {
            const dialog = newFlowRestoreDialog([versionItem(1, LEAD_ROUTER, true), versionItem(2, LEAD_ROUTER, true)]);
            expect(dialog?.title).toBe('Some flows are in the recycle bin');
            expect(dialog?.confirmText).toBe('Create flow');
        });

        it('counts a new flow per binned flow, even when two of those flows share a name', () => {
            const dialog = newFlowRestoreDialog([
                versionItem(1, { id: 21, name: 'Flow A' }, true),
                versionItem(2, { id: 22, name: 'Flow A' }, true),
            ]);
            expect(dialog?.message).toContain('2 new flows');
            expect(dialog?.confirmText).toBe('Create flows');
        });

        it('names the new flow instead of a rename or the links in a single-item toast', () => {
            expect(
                restoreSuccessMessage({
                    source: 'flow_version',
                    name: 'v3 #2',
                    renamedFrom: 'v3',
                    linksRestored: false,
                    createdFlow: { id: 42, name: 'Lead Router from v3' },
                })
            ).toBe(`Flow 'Lead Router from v3' created from version 'v3 #2'`);
        });

        it('sums up a bulk restore with both renames and new flows', () => {
            const leadRouter = { id: 42, name: 'Lead Router from v2' };
            expect(
                restoreResultMessage({
                    restored: [
                        {
                            source: 'flow_version',
                            name: 'v1 #2',
                            renamedFrom: 'v1',
                            linksRestored: true,
                            createdFlow: leadRouter,
                        },
                        {
                            source: 'flow_version',
                            name: 'v2',
                            renamedFrom: null,
                            linksRestored: true,
                            createdFlow: leadRouter,
                        },
                        {
                            source: 'flow_version',
                            name: 'v3',
                            renamedFrom: null,
                            linksRestored: true,
                            createdFlow: { id: 43, name: 'Digest from v3' },
                        },
                        {
                            source: 'flow_version',
                            name: 'v4',
                            renamedFrom: null,
                            linksRestored: false,
                            createdFlow: null,
                        },
                    ],
                    failed: [],
                })
            ).toBe(
                `4 restored, 1 renamed: v1 → v1 #2. 2 new flows created. Links from other items, if any, aren't restored.`
            );
        });
    });

    describe('bulk', () => {
        it('lists the first three names and how many more in the delete dialog', () => {
            const dialog = purgeSelectedConfirmationDialog(['a', 'b', '<c>', 'd', 'e']);
            expect(dialog.message).toContain(
                '<strong>a</strong>, <strong>b</strong>, <strong>&lt;c&gt;</strong> and 2 more'
            );
        });

        it('joins two names with "and"', () => {
            expect(purgeSelectedConfirmationDialog(['a', 'b']).message).toContain(
                '<strong>a</strong> and <strong>b</strong> will be deleted'
            );
        });

        it('asks to type a phrase only to empty the whole bin', () => {
            expect(purgeSelectedConfirmationDialog(['a', 'b']).verification).toBeUndefined();
            const emptyBin = emptyRecycleBinConfirmationDialog([
                RECYCLE_BIN_TAB_BY_KEY.flows,
                RECYCLE_BIN_TAB_BY_KEY.tools,
            ]);
            expect(emptyBin.verification).toEqual({ phrase: 'empty-recycle-bin' });
            expect(emptyBin.message).toContain('<strong>Flows</strong>, <strong>Tools</strong>');
        });

        it('sums up a restore with its renames, and keeps the single-item wording for one', () => {
            expect(
                restoreResultMessage({
                    restored: [
                        {
                            source: 'flow',
                            name: 'Report #2',
                            renamedFrom: 'Report',
                            linksRestored: false,
                            createdFlow: null,
                        },
                        { source: 'flow', name: 'a', renamedFrom: null, linksRestored: false, createdFlow: null },
                        { source: 'flow', name: 'b', renamedFrom: null, linksRestored: false, createdFlow: null },
                        { source: 'flow', name: 'c', renamedFrom: null, linksRestored: false, createdFlow: null },
                        { source: 'flow', name: 'd', renamedFrom: null, linksRestored: false, createdFlow: null },
                    ],
                    failed: [],
                })
            ).toBe(`5 restored, 1 renamed: Report → Report #2. Links from other items, if any, aren't restored.`);
            expect(
                restoreResultMessage({
                    restored: [
                        { source: 'flow', name: 'a', renamedFrom: null, linksRestored: false, createdFlow: null },
                    ],
                    failed: [],
                })
            ).toBe(`"a" restored. Links from other items, if any, aren't restored.`);
            expect(restoreResultMessage({ restored: [], failed: [] })).toBeNull();
        });

        it('sums up a purge', () => {
            expect(purgeResultMessage({ purgedCount: 1, failed: [] }, 'Report')).toBe('"Report" deleted permanently.');
            expect(purgeResultMessage({ purgedCount: 4, failed: [] })).toBe('4 items deleted permanently.');
            expect(purgeResultMessage({ purgedCount: 0, failed: [] })).toBeNull();
        });

        it('lists the first three failures with their reasons', () => {
            const failed = ['a', 'b', 'c', 'd'].map((name) => ({ name, message: 'Locked.' }));
            expect(failedItemsMessage('restore', failed)).toBe(
                `Couldn't restore 4 items. "a": Locked. "b": Locked. "c": Locked. …and 1 more.`
            );
            expect(failedItemsMessage('delete', [])).toBeNull();
        });

        it('says how many items emptying left in the bin', () => {
            expect(leftInBinMessage(1)).toBe('1 item is still in the recycle bin. Try emptying it again.');
            expect(leftInBinMessage(7)).toBe('7 items are still in the recycle bin. Try emptying it again.');
            expect(leftInBinMessage(0)).toBeNull();
        });

        it('explains a 404 of a bulk call, and leaves a 403 to the interceptor', () => {
            expect(bulkActionErrorMessage(httpError(404), 'restore')).toBe(
                'Some of these items are no longer in the recycle bin. The list has been refreshed.'
            );
            expect(bulkActionErrorMessage(httpError(403), 'delete')).toBeNull();
        });
    });
});
