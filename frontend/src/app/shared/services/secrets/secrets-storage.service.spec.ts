import { TestBed } from '@angular/core/testing';
import { ActionCode, Secret } from '@shared/models';
import { firstValueFrom, of, throwError } from 'rxjs';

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
    it('offers live secrets only, until a binned one is the picked value', async () => {
        const { storage } = setup();
        await firstValueFrom(storage.getSecrets());

        expect(storage.selectItems(null).map((item) => item.value)).toEqual([1]);
        expect(storage.selectItems([1, 7])).toEqual([
            { name: 'OpenAI key', value: 1, tip: '••••abcd' },
            { name: 'Old key (in the recycle bin)', value: 7 },
        ]);
        expect(storage.isBinned(7)).toBe(true);
    });

    it('keeps the live list when the recycle bin cannot be read', async () => {
        const { storage } = setup(throwError(() => new Error('forbidden')));

        expect(await firstValueFrom(storage.getSecrets())).toEqual([LIVE]);
        expect(storage.binnedSecrets()).toEqual([]);
    });

    it('moves a deleted secret to the recycle bin, so a picker still holding it names it', async () => {
        const { storage } = setup(of([]));
        await firstValueFrom(storage.getSecrets());

        await firstValueFrom(storage.deleteSecret(1));

        expect(storage.secrets()).toEqual([]);
        expect(storage.selectItems(1)).toEqual([{ name: 'OpenAI key (in the recycle bin)', value: 1 }]);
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
});
