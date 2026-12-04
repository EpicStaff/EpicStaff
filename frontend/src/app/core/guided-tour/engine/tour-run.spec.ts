import { TourContent } from '../model/tour-content';
import { TourDefinition, TourStep } from '../model/tour-definition';
import { TourDefinitionFactory } from '../registry/guided-tour-registry.service';
import { GuidedTourTestbed, setUpGuidedTourTestbed } from '../testing/guided-tour-testing';

function content(title: string): TourContent {
    return { title, body: [] };
}

/** A content function that fails, like a definition with a bug in it. */
function failingContent(): TourContent {
    throw new Error('The content function failed');
}

function tourOf(key: string, steps: TourStep[]): TourDefinitionFactory {
    return (): TourDefinition => ({
        key,
        label: key,
        icon: 'help',
        autoStart: 'manual',
        isAvailable: () => true,
        steps,
    });
}

const TOURS: TourDefinitionFactory[] = [
    tourOf('walk', [
        { id: 'pick', content: content('Pick') },
        { id: 'list', content: content('List') },
        { id: 'key', content: content('Key'), back: { toStep: 'pick' } },
        { id: 'last', content: content('Last') },
    ]),
    tourOf('waiting', [
        { id: 'start', content: content('Start') },
        { id: 'late', content: content('Late'), target: { anchor: 'late', side: 'top', waitMs: 1500 } },
    ]),
    tourOf('clicking', [
        {
            id: 'open',
            content: content('Open it'),
            target: { anchor: 'opener', side: 'bottom' },
            advance: { kind: 'target-click', timing: 'after-target' },
            buttons: { next: false },
        },
        { id: 'result', content: content('Result') },
    ]),
    tourOf('failing-later', [
        { id: 'fine', content: content('Fine') },
        { id: 'broken', content: failingContent },
    ]),
];

describe('TourRun', () => {
    let testbed: GuidedTourTestbed;

    beforeEach(() => {
        testbed = setUpGuidedTourTestbed({ tours: TOURS });
    });

    afterEach(() => {
        testbed.cleanUp();
        vi.useRealTimers();
    });

    function shownTitle(): string | undefined {
        return testbed.renderer().view?.content.title;
    }

    it('walks Next and Back, going Back to the step the definition names, and saves the tour after the last step', async () => {
        await testbed.service.start('walk');
        const renderer = testbed.renderer();

        renderer.press('next');
        renderer.press('next');
        expect(shownTitle()).toBe('Key');
        renderer.press('back');
        expect(shownTitle()).toBe('Pick');
        expect(testbed.progressStore.savedTourKeys).toEqual([]);

        renderer.press('next');
        renderer.press('next');
        renderer.press('next');
        renderer.press('next');

        expect(renderer.isDisposed).toBe(true);
        expect(testbed.progressStore.savedTourKeys).toEqual(['walk']);
    });

    it('moves on for a click on the target, not for a click elsewhere', async () => {
        const opener = testbed.appendAnchor('opener');
        const elsewhere = testbed.appendAnchor('elsewhere');
        await testbed.service.start('clicking');

        elsewhere.click();
        expect(shownTitle()).toBe('Open it');

        opener.appendChild(document.createElement('button')).click();
        expect(shownTitle()).toBe('Result');
    });

    it('ends the tour unsaved, and logs, when a step fails', async () => {
        const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
        await testbed.service.start('failing-later');

        testbed.renderer().press('next');

        expect(testbed.service.activeTour()).toBeNull();
        expect(testbed.renderer().isDisposed).toBe(true);
        expect(testbed.progressStore.savedTourKeys).toEqual([]);
        expect(consoleError).toHaveBeenCalled();
        consoleError.mockRestore();
    });

    it('still ends, and saves, on close while the next step waits for its target', async () => {
        vi.useFakeTimers();
        await testbed.service.start('waiting');
        testbed.renderer().press('next');

        testbed.renderer().press('close');

        expect(testbed.renderer().isDisposed).toBe(true);
        expect(testbed.progressStore.savedTourKeys).toEqual(['waiting']);
    });
});
