import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { BulkDeleteGroup, BulkDeleteOutcome, BulkDeleteResponse, BulkDeleteTarget } from '@shared/models';
import { of, throwError } from 'rxjs';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastService } from '../../../services/notifications';
import { BulkDeleteService } from './bulk-delete.service';

interface MockTarget {
    previewBulkDelete: ReturnType<typeof vi.fn>;
    bulkDelete: ReturnType<typeof vi.fn>;
    removeFromCache: ReturnType<typeof vi.fn>;
}

type ToastKind = 'success' | 'warning' | 'error';

const FLOW_LABEL = { singular: 'flow', plural: 'flows' };

function createTarget(): MockTarget {
    return { previewBulkDelete: vi.fn(), bulkDelete: vi.fn(), removeFromCache: vi.fn() };
}

function buildGroup(
    mock: MockTarget,
    ids: number[],
    options: { recycle?: boolean; label?: typeof FLOW_LABEL } = {}
): BulkDeleteGroup {
    const group: BulkDeleteGroup = {
        target: mock as unknown as BulkDeleteTarget,
        label: options.label ?? FLOW_LABEL,
        items: ids.map((id) => ({ id, name: `Item ${id}` })),
    };
    return options.recycle ? { ...group, recycleBin: { retentionDays: 30 } } : group;
}

function buildResponse(overrides: Partial<BulkDeleteResponse> = {}): BulkDeleteResponse {
    return {
        dry_run: true,
        deleted_count: 0,
        deleted_ids: [],
        deletable_ids: [],
        not_found_ids: [],
        skipped: [],
        usage: {},
        ...overrides,
    };
}

describe('BulkDeleteService', () => {
    let dialog: { open: ReturnType<typeof vi.fn> };
    let toast: Record<ToastKind, ReturnType<typeof vi.fn>>;
    let service: BulkDeleteService;

    beforeEach(() => {
        dialog = { open: vi.fn() };
        toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn() };
        TestBed.configureTestingModule({
            providers: [
                { provide: Dialog, useValue: dialog as unknown as Dialog },
                { provide: ToastService, useValue: toast as unknown as ToastService },
            ],
        });
        service = TestBed.inject(BulkDeleteService);
    });

    function run(groups: BulkDeleteGroup[]): BulkDeleteOutcome[][] {
        const emissions: BulkDeleteOutcome[][] = [];
        service.run(groups).subscribe((outcomes) => emissions.push(outcomes));
        return emissions;
    }

    it('refuses more than 500 items with a warning, before asking the backend anything', () => {
        const target = createTarget();
        const ids = Array.from({ length: 501 }, (_, index) => index + 1);

        expect(run([buildGroup(target, ids)])).toEqual([]);
        expect(toast.warning).toHaveBeenCalled();
        expect(target.previewBulkDelete).not.toHaveBeenCalled();
    });

    it.each<{ answer: string; confirmed: boolean; deleted: number[][] }>([
        { answer: 'cancels', confirmed: false, deleted: [] },
        { answer: 'confirms', confirmed: true, deleted: [[1, 2]] },
    ])(
        'drops ids the preview no longer finds and, when the user $answer, deletes only the deletable ones',
        ({ confirmed, deleted }) => {
            const target = createTarget();
            target.previewBulkDelete.mockReturnValue(
                of(
                    buildResponse({
                        deletable_ids: [1, 2],
                        not_found_ids: [9],
                        skipped: [{ id: 3, reason: 'in_use_restricted' }],
                    })
                )
            );
            target.bulkDelete.mockReturnValue(of(buildResponse({ deleted_ids: [1, 2], deleted_count: 2 })));
            dialog.open.mockReturnValue({ closed: of(confirmed) });

            run([buildGroup(target, [1, 2, 3, 9])]);

            expect(target.removeFromCache).toHaveBeenCalledWith([9]);
            expect(target.bulkDelete.mock.calls).toEqual(deleted.map((ids) => [ids]));
        }
    );

    it('deletes nothing when the preview found nothing deletable, even if the dialog closes with a confirm', () => {
        const target = createTarget();
        target.previewBulkDelete.mockReturnValue(
            of(buildResponse({ deletable_ids: [], skipped: [{ id: 1, reason: 'protected' }] }))
        );
        dialog.open.mockReturnValue({ closed: of(true) });

        expect(run([buildGroup(target, [1])])).toEqual([]);
        expect(target.bulkDelete).not.toHaveBeenCalled();
    });

    it('opens no dialog and deletes nothing when the preview fails', () => {
        const target = createTarget();
        target.previewBulkDelete.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 500,
                        error: {
                            type: 'server_error',
                            errors: [{ code: 'unknown', detail: 'Server exploded', attr: null, context: null }],
                        },
                    })
            )
        );

        expect(run([buildGroup(target, [1])])).toEqual([]);
        expect(dialog.open).not.toHaveBeenCalled();
        expect(target.bulkDelete).not.toHaveBeenCalled();
    });

    it('emits every group outcome when one group fails and another succeeds', () => {
        const flows = createTarget();
        const agents = createTarget();
        flows.previewBulkDelete.mockReturnValue(of(buildResponse({ deletable_ids: [1] })));
        agents.previewBulkDelete.mockReturnValue(of(buildResponse({ deletable_ids: [2] })));
        flows.bulkDelete.mockReturnValue(of(buildResponse({ deleted_ids: [1], deleted_count: 1 })));
        const httpError = new HttpErrorResponse({ status: 500 });
        agents.bulkDelete.mockReturnValue(throwError(() => httpError));
        dialog.open.mockReturnValue({ closed: of(true) });
        const flowGroup = buildGroup(flows, [1]);
        const agentGroup = buildGroup(agents, [2], { label: { singular: 'agent', plural: 'agents' } });

        const emissions = run([flowGroup, agentGroup]);

        expect(emissions).toHaveLength(1);
        expect(emissions[0].find((outcome) => outcome.group === flowGroup)?.response?.deleted_count).toBe(1);
        expect(emissions[0].find((outcome) => outcome.group === agentGroup)?.error).toBe(httpError);
    });
});
