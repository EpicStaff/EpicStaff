import { EMPTY_FLOWS_FILTER, FlowsFilterState } from '../models/flow-filter.model';
import { buildFlowPresetBody, restoreFlowPresetState } from './flow-filter-preset-body.util';

describe('flow filter preset body', () => {
    it('restores the saved filter from the body it was saved as', () => {
        const state: FlowsFilterState = {
            ...EMPTY_FLOWS_FILTER,
            sortOrder: 'last_modified',
            includedFlowIds: [1, 2],
            includedLabelIds: [5, 6],
        };

        expect(restoreFlowPresetState(buildFlowPresetBody(state))).toEqual(state);
    });

    it.each<[string, Record<string, unknown>, Partial<FlowsFilterState>]>([
        ['an empty body as the default filter', {}, {}],
        [
            'an incomplete body over the defaults',
            { sortOrder: 'name_desc', includedFlowIds: [1] },
            { sortOrder: 'name_desc', includedFlowIds: [1] },
        ],
        ['a body without unknown keys', { unknownKey: 'garbage', sortOrder: 'name_asc' }, { sortOrder: 'name_asc' }],
        [
            'values of the wrong type as the defaults',
            { sortOrder: 123, includedFlowIds: 'not-an-array', includedLabelIds: 7, customConditions: {} },
            {},
        ],
        [
            'null custom conditions as the default conditions, keeping the other fields',
            { customConditions: null, includedLabelIds: [5] },
            { includedLabelIds: [5] },
        ],
    ])('restores %s', (_case, body, expected) => {
        expect(restoreFlowPresetState(body)).toEqual({ ...EMPTY_FLOWS_FILTER, ...expected });
    });
});
