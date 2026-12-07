import { signal, WritableSignal } from '@angular/core';

import { TourDefinition, TourStep } from '../model/tour-definition';
import { TourIntent } from '../renderer/tour-renderer';
import { GuidedTourTestbed, setUpGuidedTourTestbed } from '../testing/guided-tour-testing';

const TWO_STEPS: TourStep[] = [
    { id: 'welcome', content: { title: 'Welcome', body: [] } },
    { id: 'done', content: { title: 'Done', body: [] } },
];

/** Runs `action` as a production build would (no dev mode). */
async function inProduction(action: () => void | Promise<void>): Promise<void> {
    vi.stubGlobal('ngDevMode', false);
    try {
        await action();
    } finally {
        vi.unstubAllGlobals();
    }
}

describe('GuidedTourService', () => {
    let testbed: GuidedTourTestbed;
    let isIntroAvailable: WritableSignal<boolean>;
    let isGuideAvailable: WritableSignal<boolean>;
    /** Keys of the tours whose `isAvailable` throws, like a definition with a bug in it. */
    let toursWithFailingAvailability: Set<string>;

    function availability(key: string, isAvailable: () => boolean): () => boolean {
        return () => {
            if (toursWithFailingAvailability.has(key)) {
                throw new Error(`The availability check of "${key}" failed`);
            }
            return isAvailable();
        };
    }

    /** Auto-starts until completed. */
    function introTour(): TourDefinition {
        return {
            key: 'intro',
            label: 'Intro',
            icon: 'help',
            autoStart: 'until-completed',
            isAvailable: availability('intro', () => isIntroAvailable()),
            steps: TWO_STEPS,
        };
    }

    /** Started by the user only. */
    function guideTour(): TourDefinition {
        return {
            ...introTour(),
            key: 'guide',
            label: 'Guide',
            autoStart: 'manual',
            isAvailable: availability('guide', () => isGuideAvailable()),
        };
    }

    /** Auto-starts until completed, after intro. */
    function laterTour(): TourDefinition {
        return { ...introTour(), key: 'later', label: 'Later', isAvailable: () => true };
    }

    /** Started by the user only; Escape ends it where the close button shows, which the second step hides. */
    function escapableTour(): TourDefinition {
        return {
            ...guideTour(),
            key: 'escapable',
            label: 'Escapable',
            isAvailable: () => true,
            closeOnEscape: true,
            steps: [TWO_STEPS[0], { ...TWO_STEPS[1], buttons: { close: false } }],
        };
    }

    beforeEach(() => {
        isIntroAvailable = signal(true);
        isGuideAvailable = signal(true);
        toursWithFailingAvailability = new Set();
        testbed = setUpGuidedTourTestbed({ tours: [introTour, guideTour, laterTour, escapableTour] });
    });

    async function signIn(userId = 1, completedTourKeys: string[] = []): Promise<void> {
        testbed.progressStore.signIn(userId, completedTourKeys);
        await testbed.settle();
    }

    afterEach(() => testbed.cleanUp());

    it('offers and starts only the tours the user can take', async () => {
        isGuideAvailable.set(false);

        expect(testbed.service.replayableTours().map((tour) => tour.key)).toEqual(['intro', 'later', 'escapable']);
        await testbed.service.start('guide');
        expect(testbed.renderers).toHaveLength(0);
        expect(testbed.service.activeTour()).toBeNull();
    });

    it('saves nothing when the tour is stopped', async () => {
        await testbed.service.start('guide');

        testbed.service.stop();

        expect(testbed.renderer().isDisposed).toBe(true);
        expect(testbed.service.activeTour()).toBeNull();
        expect(testbed.progressStore.savedTourKeys).toEqual([]);
    });

    it.each<[exit: string, intents: TourIntent[]]>([
        ['Finish on the last step', ['next', 'next']],
        ['Skip', ['skip']],
        ['the close button', ['close']],
    ])('saves %s as completed, once, and ends the tour', async (_exit, intents) => {
        await testbed.service.start('guide');
        const renderer = testbed.renderer();

        intents.forEach((intent) => renderer.press(intent));
        renderer.press('close');

        expect(renderer.isDisposed).toBe(true);
        expect(testbed.service.activeTour()).toBeNull();
        expect(testbed.progressStore.savedTourKeys).toEqual(['guide']);
    });

    it.each<[description: string, key: string, step: number, isDisposed: boolean, savedTourKeys: string[]]>([
        ['is ignored by a tour that does not allow it', 'guide', 0, false, []],
        [
            'ends, and saves, a tour that allows it, on a step with the close button',
            'escapable',
            0,
            true,
            ['escapable'],
        ],
        ['is ignored on a step without the close button, even in a tour that allows it', 'escapable', 1, false, []],
    ])('Escape %s', async (_description, key, step, isDisposed, savedTourKeys) => {
        await testbed.service.start(key);
        for (let pressed = 0; pressed < step; pressed++) {
            testbed.renderer().press('next');
        }

        testbed.renderer().press('escape');

        expect(testbed.renderer().isDisposed).toBe(isDisposed);
        expect(testbed.progressStore.savedTourKeys).toEqual(savedTourKeys);
    });

    it('auto-starts, once signed in, the first auto-start tour the user has not completed', async () => {
        testbed.connectAppShell();

        await signIn(1, ['intro']);

        expect(testbed.service.activeTour()?.key).toBe('later');
        expect(testbed.renderers).toHaveLength(1);
    });

    describe('auto-start', () => {
        it('decides once per user: an ended tour does not start again', async () => {
            // A failed save leaves the tour uncompleted, so only that decision keeps it from starting again.
            const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
            testbed.progressStore.failSaves = true;
            testbed.connectAppShell();
            await signIn(1, ['later']);

            testbed.renderer().press('close');
            await testbed.settle();

            expect(testbed.renderers).toHaveLength(1);
            expect(testbed.service.activeTour()).toBeNull();
            consoleError.mockRestore();
        });

        it('does not start while the user cannot take the tour, and does once they can (org switch)', async () => {
            isIntroAvailable.set(false);
            testbed.connectAppShell();
            await signIn(1, ['later']);
            expect(testbed.renderers).toHaveLength(0);

            isIntroAvailable.set(true);
            await testbed.settle();

            expect(testbed.service.activeTour()?.key).toBe('intro');
        });

        it('re-arms on sign-out: the same user signing in again gets the tour again', async () => {
            testbed.connectAppShell();
            await signIn(1, ['later']);
            testbed.service.stop();

            testbed.progressStore.signOut();
            await testbed.settle();
            await signIn(1, ['later']);

            expect(testbed.renderers).toHaveLength(2);
            expect(testbed.service.activeTour()?.key).toBe('intro');
        });

        it('decides afresh for another user', async () => {
            testbed.connectAppShell();
            await signIn(1, ['later']);
            testbed.service.stop();

            await signIn(2, ['later']);

            expect(testbed.renderers).toHaveLength(2);
            expect(testbed.service.activeTour()?.key).toBe('intro');
        });

        it('never starts a manual tour by itself', async () => {
            testbed.connectAppShell();

            await signIn(1, ['intro', 'later']);

            expect(testbed.renderers).toHaveLength(0);
        });
    });

    it('in production, counts a tour whose availability check throws as unavailable, without holding up the others', async () => {
        const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
        toursWithFailingAvailability.add('intro');

        await inProduction(async () => {
            expect(testbed.service.replayableTours().map((tour) => tour.key)).toEqual(['guide', 'later', 'escapable']);
            await testbed.service.start('intro');
            expect(testbed.renderers).toHaveLength(0);

            testbed.connectAppShell();
            testbed.progressStore.signIn(1);
            await testbed.settle();
        });

        expect(testbed.service.activeTour()?.key).toBe('later');
        consoleError.mockRestore();
    });
});
