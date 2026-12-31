import { GetDefaultModelsResponse } from '@shared/models';
import { BinnedModelConfigsService, DefaultModelsStorageService } from '@shared/services';
import { catchError, defer, map, Observable, of } from 'rxjs';

/** The roles of the organization's default models that the flow editor follows. */
export type OrgDefaultLlmRole = keyof Pick<GetDefaultModelsResponse, 'agent_llm_config' | 'cdt_llm_config'>;

/**
 * The organization's default config of `role`: its id, `null` when the organization has none, or `undefined` while
 * the defaults have not loaded, so a caller can tell "no default" from "not known yet" and warn only about the first.
 */
export function loadedOrgDefaultConfigId(
    storage: Pick<DefaultModelsStorageService, 'isDefaultModelsLoaded' | 'defaultModels'>,
    role: OrgDefaultLlmRole
): number | null | undefined {
    if (!storage.isDefaultModelsLoaded()) return undefined;
    return storage.defaultModels()?.[role] ?? null;
}

/**
 * The organization's default config of `role` once the defaults are known: at once (synchronously) when they have
 * loaded, after loading them otherwise. For a node the user creates, whose model must not depend on whether the flow
 * page's own defaults request has returned yet. `null` when the organization has none, when it is in the recycle bin
 * (the server refuses a new node that follows it), or when the defaults failed to load.
 * shortcut: it does not wait for the binned names, which the flow page loads; wait for them if the page stops doing so.
 */
export function orgDefaultConfigIdWhenLoaded(
    storage: Pick<DefaultModelsStorageService, 'isDefaultModelsLoaded' | 'defaultModels' | 'loadDefaultModels'>,
    binnedModelConfigs: Pick<BinnedModelConfigsService, 'nameOf'>,
    role: OrgDefaultLlmRole
): Observable<number | null> {
    return defer(() => {
        const loadedConfigId = loadedOrgDefaultConfigId(storage, role);
        if (loadedConfigId !== undefined) return of(loadedConfigId);
        return storage.loadDefaultModels().pipe(
            map((models) => models?.[role] ?? null),
            catchError(() => of(null))
        );
    }).pipe(map((configId) => (binnedModelConfigs.nameOf('llm', configId) === null ? configId : null)));
}
