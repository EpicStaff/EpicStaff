import { catchError, map, Observable, of } from 'rxjs';

import { AuditFieldCatalog } from '../models/audit-domain.models';
import { AuditFilterState } from '../models/audit-filter.models';
import { AuditPresetsApiService } from '../services/audit-presets-api.service';
import { restorePresetState } from './audit-preset-body.util';

/**
 * The filter preset `presetId` of the catalog's domain holds, restored as the presets panel restores it on a pick.
 * `null` when the preset is not among the ones the user may see (deleted, unshared), holds no filter, or the list
 * cannot be loaded.
 */
export function loadAuditPresetState(
    presetsApi: AuditPresetsApiService,
    catalog: AuditFieldCatalog,
    presetId: number
): Observable<AuditFilterState | null> {
    return presetsApi.getPresets(catalog.domain).pipe(
        map((presets) => {
            const preset = presets.find((candidate) => candidate.id === presetId);
            return preset === undefined ? null : restorePresetState(preset.filter_body, catalog);
        }),
        catchError(() => of(null))
    );
}
