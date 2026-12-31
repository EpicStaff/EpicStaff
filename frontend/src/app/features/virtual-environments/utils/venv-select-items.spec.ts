import { Venv, VenvStatus } from '../models/venv.model';
import { toDefaultEnvironmentItem, toVenvSelectItems } from './venv-select-items';

function venv(id: number, name: string, isFavorite: boolean, status: VenvStatus = 'completed'): Venv {
    return {
        id,
        name,
        libs: [],
        status,
        error: null,
        owner: null,
        created_at: null,
        is_favorite: isFavorite,
        is_default: false,
    };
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

    it('names a venv status in the picker only when it is not ready', () => {
        const tips = toVenvSelectItems([
            venv(1, 'a', false, 'processing'),
            venv(2, 'b', false, 'completed'),
            venv(3, 'c', false, 'waiting'),
            // A status from a newer sandbox service than this build knows.
            venv(4, 'd', false, 'hibernating' as VenvStatus),
        ]).map((item) => item.tip);

        expect(tips).toEqual(['Building', undefined, 'Waiting', 'Unknown']);
    });

    it('marks only the default venv', () => {
        const items = toVenvSelectItems([{ ...venv(1, 'common', false), is_default: true }, venv(2, 'other', false)]);

        expect(items.map((item) => item.subtitle)).toEqual(['Default', undefined]);
    });

    it.each([
        {
            case: 'an organization default',
            venvs: [venv(1, 'other', false), { ...venv(2, 'common', false), is_default: true }],
            shown: 'common',
        },
        { case: 'no organization default', venvs: [venv(1, 'other', false)], shown: 'System default' },
    ])('names what the no-venv option runs in with $case', ({ venvs, shown }) => {
        const item = toDefaultEnvironmentItem(venvs);

        expect(item.value).toBeNull();
        expect(item.meta).toBe(shown);
    });
});
