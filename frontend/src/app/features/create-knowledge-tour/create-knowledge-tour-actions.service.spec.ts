import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { CreateKnowledgeTourActions } from './create-knowledge-tour-actions.service';

describe('CreateKnowledgeTourActions', () => {
    let facade: CreateKnowledgeTourActions;

    beforeEach(() => {
        facade = TestBed.inject(CreateKnowledgeTourActions);
    });

    describe('registerPickedFileCount', () => {
        it('reads through the registered signal and returns false when no registration exists', () => {
            expect(facade.hasPickedFiles()).toBe(false);

            const count = signal(2);
            facade.registerPickedFileCount(count);

            expect(facade.hasPickedFiles()).toBe(true);
        });

        it('clears only its own registration on unregister', () => {
            const first = signal(1);
            const unregisterFirst = facade.registerPickedFileCount(first);
            const second = signal(3);
            facade.registerPickedFileCount(second);
            // The second registration wins; unregistering the first (stale) must not wipe the second.
            unregisterFirst();

            expect(facade.hasPickedFiles()).toBe(true);
        });
    });

    describe('registerSelectedRag', () => {
        it('hasSelectedRag is false when nothing is registered', () => {
            expect(facade.hasSelectedRag()).toBe(false);
        });

        it('hasSelectedRag reflects the registered signal synchronously (no effect in the chain)', () => {
            const selected = signal<string | null>(null);
            facade.registerSelectedRag(selected);

            expect(facade.hasSelectedRag()).toBe(false);

            selected.set('naive');

            expect(facade.hasSelectedRag()).toBe(true);
        });

        it('treats the empty string as "not selected"', () => {
            const selected = signal<string | null>('');
            facade.registerSelectedRag(selected);

            expect(facade.hasSelectedRag()).toBe(false);
        });

        it('clears only its own registration on unregister', () => {
            const first = signal<string | null>('naive');
            const unregisterFirst = facade.registerSelectedRag(first);
            const second = signal<string | null>('graph');
            facade.registerSelectedRag(second);
            unregisterFirst();

            expect(facade.hasSelectedRag()).toBe(true);
        });
    });

    describe('registerSelectedEmbedder', () => {
        it('hasSelectedEmbedder is false when nothing is registered', () => {
            expect(facade.hasSelectedEmbedder()).toBe(false);
        });

        it('hasSelectedEmbedder reflects the registered signal synchronously', () => {
            const selected = signal<number | null>(null);
            facade.registerSelectedEmbedder(selected);

            expect(facade.hasSelectedEmbedder()).toBe(false);

            selected.set(42);

            expect(facade.hasSelectedEmbedder()).toBe(true);
        });

        it('clears only its own registration on unregister', () => {
            const first = signal<number | null>(1);
            const unregisterFirst = facade.registerSelectedEmbedder(first);
            const second = signal<number | null>(2);
            facade.registerSelectedEmbedder(second);
            unregisterFirst();

            expect(facade.hasSelectedEmbedder()).toBe(true);
        });
    });
});
