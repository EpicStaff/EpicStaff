import { Venv, VenvStatus } from '../models/venv.model';
import { toVenvSelectItems } from './venv-select-items';

function venv(id: number, name: string, isFavorite: boolean, status: VenvStatus = 'completed'): Venv {
    return { id, name, libs: [], status, error: null, owner: null, created_at: null, is_favorite: isFavorite };
}

describe('toVenvSelectItems', () => {
    it('puts favorites first in the given order and blocks picking a failed venv', () => {
        const items = toVenvSelectItems([
            venv(1, 'b', false, 'failed'),
            venv(2, 'z', true, 'processing'),
            venv(3, 'a', false),
            venv(4, 'y', true),
        ]);

        expect(items.map(({ value, group, disabled }) => ({ value, group, disabled }))).toEqual([
            { value: 2, group: 'Favorite', disabled: false },
            { value: 4, group: 'Favorite', disabled: false },
            { value: 1, group: 'Others', disabled: true },
            { value: 3, group: 'Others', disabled: false },
        ]);
    });
});
