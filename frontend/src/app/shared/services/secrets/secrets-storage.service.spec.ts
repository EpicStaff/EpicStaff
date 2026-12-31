import { TestBed } from '@angular/core/testing';
import { ActionCode, Secret } from '@shared/models';
import { firstValueFrom, of, Subject, throwError } from 'rxjs';

import { SecretsApiService } from './secrets-api.service';
import { SecretsStorageService } from './secrets-storage.service';

const LIVE = {
    id: 1,
    name: 'OpenAI key',
    tail: 'abcd',
    entity_actions_allowed: [ActionCode.Read, ActionCode.Use],
} as Secret;
/** Seen, but not usable: the user's role gives View on it and no Use. */
const SEEN_ONLY = { id: 2, name: 'Payroll key', tail: 'wxyz', entity_actions_allowed: [ActionCode.Read] } as Secret;
const BINNED = { id: 7, name: 'Old key' };
const CREATED_BY_IMPORT = { id: 2, name: 'SLACK_TOKEN', tail: '' } as Secret;

function setup(binned$ = of([BINNED]), live: Secret[] = [LIVE]) {
    const api = {
        getSecrets: vi.fn().mockReturnValue(of(live)),
        getBinnedSecrets: vi.fn().mockReturnValue(binned$),
        deleteSecret: vi.fn().mockReturnValue(of(undefined)),
    };
    TestBed.configureTestingModule({ providers: [{ provide: SecretsApiService, useValue: api }] });
    return { storage: TestBed.inject(SecretsStorageService), api };
}

describe('SecretsStorageService', () => {
    it('offers live secrets only, and names a picked binned or just-deleted secret as in the recycle bin', async () => {
        const { storage } = setup();
        await firstValueFrom(storage.getSecrets());

        expect(storage.selectItems(null).map((item) => item.value)).toEqual([1]);

        await firstValueFrom(storage.deleteSecret(1));

        expect(storage.secrets()).toEqual([]);
        expect(storage.selectItems([1, 7])).toEqual([
            { name: 'Old key (in the recycle bin)', value: 7 },
            { name: 'OpenAI key (in the recycle bin)', value: 1 },
        ]);
    });

    it('keeps the live list when the recycle bin cannot be read', async () => {
        const { storage } = setup(throwError(() => new Error('forbidden')));

        expect(await firstValueFrom(storage.getSecrets())).toEqual([LIVE]);
        expect(storage.binnedSecrets()).toEqual([]);
    });

    describe('a secret the user may not use', () => {
        it('is not offered, but stays shown and locked while a field holds it', async () => {
            const { storage } = setup(of([]), [LIVE, SEEN_ONLY]);
            await firstValueFrom(storage.getSecrets());

            expect(storage.selectItems(null).map((item) => item.name)).toEqual(['OpenAI key']);
            expect(storage.selectItems(2)).toEqual([
                { name: 'OpenAI key', value: 1, tip: '••••abcd' },
                { name: 'Payroll key', value: 2, tip: "You can't use this secret", icon: 'lock', disabled: true },
            ]);
            expect(storage.usableSecrets().map((secret) => secret.name)).toEqual(['OpenAI key']);
        });

        it.each([
            ['a live secret with Use', 1, true],
            ['a live secret without Use', 2, false],
            ['an id the list does not hold', 99, false],
        ])('says whether code may read %s', async (_case, secretId, usable) => {
            const { storage } = setup(of([]), [LIVE, SEEN_ONLY]);
            await firstValueFrom(storage.getSecrets());

            expect(storage.canUseSecret(secretId)).toBe(usable);
        });
    });

    describe('reloadIfLoaded', () => {
        it('requests nothing while no one has loaded the lists', async () => {
            const { storage, api } = setup();

            await firstValueFrom(storage.reloadIfLoaded());

            expect(api.getSecrets).not.toHaveBeenCalled();
            expect(storage.secretsLoaded()).toBe(false);
        });

        it('fetches the loaded lists again, replaces them and emits once the reload has landed', async () => {
            const { storage, api } = setup();
            await firstValueFrom(storage.getSecrets());
            const reloaded = new Subject<Secret[]>();
            api.getSecrets.mockReturnValue(reloaded);

            let emitted = false;
            storage.reloadIfLoaded().subscribe(() => (emitted = true));
            expect(emitted).toBe(false);
            expect(storage.secrets()).toEqual([LIVE]);

            reloaded.next([LIVE, CREATED_BY_IMPORT]);
            reloaded.complete();

            expect(emitted).toBe(true);
            expect(storage.secrets()).toEqual([LIVE, CREATED_BY_IMPORT]);
        });

        // A request already in flight was sent before the import and lacks the secrets it created.
        it.each([{ staleLands: 'before' }, { staleLands: 'after' }])(
            'fetches again although a request is in flight, and ends with the newer list when the older lands $staleLands it',
            async ({ staleLands }) => {
                const { storage, api } = setup();
                await firstValueFrom(storage.getSecrets());
                const beforeImport = new Subject<Secret[]>();
                api.getSecrets.mockReturnValue(beforeImport);
                storage.getSecrets(true).subscribe();
                const afterImport = new Subject<Secret[]>();
                api.getSecrets.mockReturnValue(afterImport);

                let emitted = false;
                storage.reloadIfLoaded().subscribe(() => (emitted = true));

                expect(api.getSecrets).toHaveBeenCalledTimes(3);
                const landBeforeImport = () => {
                    beforeImport.next([LIVE]);
                    beforeImport.complete();
                };
                if (staleLands === 'before') {
                    landBeforeImport();
                    expect(emitted).toBe(false);
                }
                afterImport.next([LIVE, CREATED_BY_IMPORT]);
                afterImport.complete();
                if (staleLands === 'after') landBeforeImport();

                expect(emitted).toBe(true);
                expect(storage.secrets()).toEqual([LIVE, CREATED_BY_IMPORT]);
            }
        );

        it('keeps the current lists and completes without an error when the reload fails', async () => {
            const { storage, api } = setup();
            await firstValueFrom(storage.getSecrets());
            api.getSecrets.mockReturnValue(throwError(() => new Error('server down')));

            await expect(firstValueFrom(storage.reloadIfLoaded())).resolves.toBeUndefined();

            expect(storage.secrets()).toEqual([LIVE]);
            expect(storage.secretsLoaded()).toBe(true);
        });
    });
});
