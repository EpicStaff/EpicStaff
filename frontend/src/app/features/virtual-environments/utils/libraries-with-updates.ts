import { Venv, VenvLib } from '../models/venv.model';

/**
 * The venv's libraries as a save sends them back, with each library in `names` set to the version the update check
 * found for it, which the build then installs exactly. The other libraries keep the version they have.
 */
export function librariesWithUpdates(venv: Venv, names: ReadonlySet<string>): VenvLib[] {
    return venv.libs.map(({ name, specification, version, available_version, description, is_custom }) => ({
        name,
        specification,
        version: names.has(name) && available_version ? available_version : version,
        description,
        is_custom,
    }));
}

/** The names of the libraries the update check found a newer allowed version for. */
export function updatableLibraryNames(venv: Venv): Set<string> {
    return new Set(venv.libs.filter((lib) => lib.available_version).map((lib) => lib.name));
}
