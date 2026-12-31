import { Venv, VenvLib } from '../models/venv.model';
import { librariesWithUpdates, updatableLibraryNames } from './libraries-with-updates';

function lib(name: string, version: string, availableVersion: string | null): VenvLib {
    return {
        name,
        specification: '>=1.0',
        version,
        available_version: availableVersion,
        description: null,
        is_custom: false,
    };
}

function venvWith(libs: VenvLib[]): Venv {
    return {
        id: 1,
        name: 'data',
        libs,
        status: 'completed',
        error: null,
        owner: null,
        created_at: null,
        is_favorite: false,
        is_default: false,
    };
}

describe('librariesWithUpdates', () => {
    const venv = venvWith([lib('pandas', '2.1.0', '2.2.0'), lib('numpy', '2.0.0', null)]);

    it('sets the libraries to update to their available version and keeps the others as they are', () => {
        expect(librariesWithUpdates(venv, new Set(['pandas']))).toEqual([
            { name: 'pandas', specification: '>=1.0', version: '2.2.0', description: null, is_custom: false },
            { name: 'numpy', specification: '>=1.0', version: '2.0.0', description: null, is_custom: false },
        ]);
    });

    it('keeps the version of a named library that has no available version', () => {
        expect(librariesWithUpdates(venv, new Set(['numpy']))[1].version).toBe('2.0.0');
    });

    it('sends no available version back: only the check writes it', () => {
        expect(librariesWithUpdates(venv, new Set()).every((sent) => !('available_version' in sent))).toBe(true);
    });
});

describe('updatableLibraryNames', () => {
    it('names the libraries with an available version', () => {
        const venv = venvWith([lib('pandas', '2.1.0', '2.2.0'), lib('numpy', '2.0.0', null)]);

        expect(updatableLibraryNames(venv)).toEqual(new Set(['pandas']));
    });
});
