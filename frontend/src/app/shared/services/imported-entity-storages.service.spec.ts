import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Secret } from '@shared/models';
import { firstValueFrom, of } from 'rxjs';

import { ImportResult } from '../../core/models/import-result.model';
import { ImportedEntityStoragesService } from './imported-entity-storages.service';
import { SecretsApiService } from './secrets/secrets-api.service';
import { SecretsStorageService } from './secrets/secrets-storage.service';

const EXISTING = { id: 1, name: 'OPENAI_KEY', tail: 'abcd' } as Secret;
const CREATED_BY_IMPORT = { id: 2, name: 'SLACK_TOKEN', tail: '' } as Secret;

/** The cached secrets list is loaded; the next fetch answers with the secret the import created as well. */
async function setupWithLoadedSecrets() {
    const api = {
        getSecrets: vi.fn().mockReturnValue(of([EXISTING])),
        getBinnedSecrets: vi.fn().mockReturnValue(of([])),
    };
    TestBed.configureTestingModule({
        providers: [provideHttpClient(), provideHttpClientTesting(), { provide: SecretsApiService, useValue: api }],
    });
    const secretsStorage = TestBed.inject(SecretsStorageService);
    await firstValueFrom(secretsStorage.getSecrets());
    api.getSecrets.mockReturnValue(of([EXISTING, CREATED_BY_IMPORT]));
    return { service: TestBed.inject(ImportedEntityStoragesService), secretsStorage, api };
}

/** An import result whose Secret entry lists these secrets as created and reused. */
function importedSecrets(
    created: { id: number; name: string }[],
    reused: { id: number; name: string }[] = []
): ImportResult {
    return {
        Secret: {
            total: created.length + reused.length,
            created: { count: created.length, items: created },
            reused: { count: reused.length, items: reused },
        },
    };
}

const SLACK_TOKEN_CREATED = { id: 2, name: 'SLACK_TOKEN' };

describe('ImportedEntityStoragesService', () => {
    it('reloads the cached secrets list when the import created secrets, and completes', async () => {
        const { service, secretsStorage } = await setupWithLoadedSecrets();

        await expect(
            firstValueFrom(service.invalidateImported(importedSecrets([SLACK_TOKEN_CREATED])).secretsReloaded)
        ).resolves.toBeUndefined();

        expect(secretsStorage.secrets()).toEqual([EXISTING, CREATED_BY_IMPORT]);
    });

    it('reloads the cached secrets list even when no one subscribes', async () => {
        const { service, secretsStorage } = await setupWithLoadedSecrets();

        service.invalidateImported(importedSecrets([SLACK_TOKEN_CREATED]));

        expect(secretsStorage.secrets()).toEqual([EXISTING, CREATED_BY_IMPORT]);
    });

    it.each<{ report: string; result: ImportResult }>([
        { report: 'no Secret entry', result: {} },
        // A reused secret is already in the cached list.
        { report: 'only reused secrets', result: importedSecrets([], [{ id: 1, name: 'OPENAI_KEY' }]) },
        {
            report: 'only secrets left unbound',
            result: {
                missing_secrets: [
                    {
                        entity_type: 'PythonNode',
                        name: 'Fetch',
                        field: 'python_code',
                        secret_name: 'GITHUB_TOKEN',
                        reason: 'not_found',
                    },
                ],
            },
        },
    ])('leaves the cached secrets list alone for $report, and completes', async ({ result }) => {
        const { service, secretsStorage, api } = await setupWithLoadedSecrets();

        await expect(firstValueFrom(service.invalidateImported(result).secretsReloaded)).resolves.toBeUndefined();

        expect(api.getSecrets).toHaveBeenCalledTimes(1);
        expect(secretsStorage.secrets()).toEqual([EXISTING]);
    });
});
