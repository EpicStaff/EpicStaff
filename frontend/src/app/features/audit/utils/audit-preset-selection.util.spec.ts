import { toggleAll } from './audit-preset-selection.util';

describe('audit preset selection', () => {
    it('toggling all selects or clears only the listed presets, keeping hidden ones', () => {
        expect([...toggleAll(new Set([1, 9]), [1, 2])].sort()).toEqual([1, 2, 9]);
        expect([...toggleAll(new Set([1, 2, 9]), [1, 2])]).toEqual([9]);
    });
});
