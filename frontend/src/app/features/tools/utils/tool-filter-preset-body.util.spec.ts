import { EMPTY_TOOLS_FILTER, ToolsFilterState } from '../models/tool-filter.model';
import { buildPresetBody, restorePresetState } from './tool-filter-preset-body.util';

describe('tool filter preset body', () => {
    it('restores every filter setting saved in a preset', () => {
        const state: ToolsFilterState = {
            showFavoriteOnly: true,
            showNotFavoriteOnly: true,
            sourceBuiltIn: true,
            sourceCustom: true,
            usageBuckets: ['shared_surface'],
            unusedOnly: true,
            sortOrder: 'name_desc',
            includedToolIds: [1, 2, 3],
            includedLabelIds: [7],
            customConditions: [
                {
                    id: 'g1',
                    join: 'or',
                    conditions: [{ id: 'c1', join: 'and', key: 'name', op: 'contains', value: 'x' }],
                },
            ],
        };

        expect(restorePresetState(JSON.parse(JSON.stringify(buildPresetBody(state))))).toEqual(state);
    });

    it('fills missing settings with defaults and ignores wrong-typed values and unknown keys', () => {
        expect(
            restorePresetState({
                unusedOnly: true,
                includedToolIds: [4],
                showFavoriteOnly: 'yes',
                sortOrder: 5,
                usageBuckets: 'agent_surface',
                includedLabelIds: '1,2',
                unknownKey: 'garbage',
            })
        ).toEqual({ ...EMPTY_TOOLS_FILTER, unusedOnly: true, includedToolIds: [4] });
    });

    it('restores null custom conditions as the default conditions, keeping the other fields', () => {
        expect(restorePresetState({ customConditions: null, includedLabelIds: [7] })).toEqual({
            ...EMPTY_TOOLS_FILTER,
            includedLabelIds: [7],
        });
    });
});
