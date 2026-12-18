import { sessionExportRequest, SessionListExportFilters } from './session-export-request.util';

describe('sessionExportRequest', () => {
    it.each<[string, ReadonlySet<number>, SessionListExportFilters, object]>([
        [
            'the selected sessions, whatever the filters',
            new Set([4, 2]),
            { graphId: 7, statuses: ['error'], errorCauseOnly: true, idSearch: '12' },
            { ids: [4, 2], export_format: 'csv' },
        ],
        [
            'every session the filters match when none is selected',
            new Set(),
            { graphId: 7, statuses: ['error', 'end'], errorCauseOnly: true, idSearch: '12' },
            { graph_id: 7, status: ['error', 'end'], is_error_cause: true, id_search: '12', export_format: 'csv' },
        ],
        [
            'every session when no filter narrows the list',
            new Set(),
            { graphId: null, statuses: [], errorCauseOnly: false, idSearch: '' },
            { export_format: 'csv' },
        ],
        ['every session when no filter is given', new Set(), {}, { export_format: 'csv' }],
        ['the sessions of flow 0, a real id', new Set(), { graphId: 0 }, { graph_id: 0, export_format: 'csv' }],
    ])('exports %s', (_case, selected, filters, expected) => {
        expect(sessionExportRequest(selected, filters, 'csv')).toEqual(expected);
    });

    it('sends graph_id and drops graph_name when both are set', () => {
        const body = sessionExportRequest(new Set(), { graphId: 7, graphNames: ['Only one'] }, 'csv');
        expect(body).toEqual({ graph_id: 7, export_format: 'csv' });
    });

    it('sends graph_name and omits graph_id when two or more flows are picked', () => {
        const body = sessionExportRequest(new Set(), { graphNames: ['A', 'B'] }, 'csv');
        expect(body).toEqual({ graph_name: ['A', 'B'], export_format: 'csv' });
    });

    it('sends trigger_type when triggerTypes is non-empty', () => {
        const body = sessionExportRequest(new Set(), { triggerTypes: ['schedule', 'webhook'] }, 'csv');
        expect(body).toEqual({ trigger_type: ['schedule', 'webhook'], export_format: 'csv' });
    });

    it('omits trigger_type when triggerTypes is empty', () => {
        const body = sessionExportRequest(new Set(), { triggerTypes: [] }, 'csv');
        expect(body).toEqual({ export_format: 'csv' });
    });

    it('sends is_test_run=true for runTypes=["test"]', () => {
        const body = sessionExportRequest(new Set(), { runTypes: ['test'] }, 'csv');
        expect(body).toEqual({ is_test_run: true, export_format: 'csv' });
    });

    it('sends is_test_run=false for runTypes=["live"]', () => {
        const body = sessionExportRequest(new Set(), { runTypes: ['live'] }, 'csv');
        expect(body).toEqual({ is_test_run: false, export_format: 'csv' });
    });

    it('omits is_test_run when both test and live are picked', () => {
        const body = sessionExportRequest(new Set(), { runTypes: ['test', 'live'] }, 'csv');
        expect(body).toEqual({ export_format: 'csv' });
    });

    it('omits is_test_run when runTypes is empty', () => {
        const body = sessionExportRequest(new Set(), { runTypes: [] }, 'csv');
        expect(body).toEqual({ export_format: 'csv' });
    });

    it('translates durationFilter lessThan to duration_lt', () => {
        const body = sessionExportRequest(new Set(), { durationFilter: { operator: 'lessThan', value: 30 } }, 'csv');
        expect(body).toEqual({ duration_lt: 30, export_format: 'csv' });
    });

    it('translates durationFilter greaterThan to duration_gt', () => {
        const body = sessionExportRequest(new Set(), { durationFilter: { operator: 'greaterThan', value: 30 } }, 'csv');
        expect(body).toEqual({ duration_gt: 30, export_format: 'csv' });
    });

    it('translates durationFilter equal to duration_gte and duration_lte', () => {
        const body = sessionExportRequest(new Set(), { durationFilter: { operator: 'equal', value: 30 } }, 'csv');
        expect(body).toEqual({ duration_gte: 30, duration_lte: 30, export_format: 'csv' });
    });

    it('translates durationFilter between to duration_gte and duration_lte', () => {
        const body = sessionExportRequest(
            new Set(),
            { durationFilter: { operator: 'between', value: 10, value2: 60 } },
            'csv'
        );
        expect(body).toEqual({ duration_gte: 10, duration_lte: 60, export_format: 'csv' });
    });

    it('sends only duration_gte for between when value2 is missing', () => {
        const body = sessionExportRequest(new Set(), { durationFilter: { operator: 'between', value: 10 } }, 'csv');
        expect(body).toEqual({ duration_gte: 10, export_format: 'csv' });
    });

    it('sends created_at_after only when dateFilter has after only', () => {
        const body = sessionExportRequest(new Set(), { dateFilter: { after: '2026-01-01', before: null } }, 'csv');
        expect(body).toEqual({ created_at_after: '2026-01-01', export_format: 'csv' });
    });

    it('sends created_at_before only when dateFilter has before only', () => {
        const body = sessionExportRequest(new Set(), { dateFilter: { after: null, before: '2026-06-01' } }, 'csv');
        expect(body).toEqual({ created_at_before: '2026-06-01', export_format: 'csv' });
    });

    it('sends both created_at bounds when dateFilter has both', () => {
        const body = sessionExportRequest(
            new Set(),
            { dateFilter: { after: '2026-01-01', before: '2026-06-01' } },
            'csv'
        );
        expect(body).toEqual({
            created_at_after: '2026-01-01',
            created_at_before: '2026-06-01',
            export_format: 'csv',
        });
    });

    it('omits created_at bounds when dateFilter has neither', () => {
        const body = sessionExportRequest(new Set(), { dateFilter: { after: null, before: null } }, 'csv');
        expect(body).toEqual({ export_format: 'csv' });
    });

    it('prefers selected ids over every filter', () => {
        const body = sessionExportRequest(
            new Set([5]),
            {
                graphId: 7,
                graphNames: ['A', 'B'],
                statuses: ['end'],
                triggerTypes: ['schedule'],
                runTypes: ['test'],
                errorCauseOnly: true,
                idSearch: '12',
                durationFilter: { operator: 'lessThan', value: 30 },
                dateFilter: { after: '2026-01-01', before: '2026-06-01' },
            },
            'csv'
        );
        expect(body).toEqual({ ids: [5], export_format: 'csv' });
    });
});
