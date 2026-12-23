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
    tourOf('next-clicks', [
        {
            id: 'open',
            content: content('Open it'),
            target: { anchor: 'opener', side: 'bottom' },
            advance: { kind: 'target-click', timing: 'after-target' },
            buttons: { next: { label: 'Next', clicksTarget: true } },
        },
        { id: 'result', content: content('Result') },
    ]),
    tourOf('next-clicks-missing', [
        {
            id: 'open',
            content: content('Open it'),
            target: { anchor: 'opener', side: 'bottom' },
            advance: { kind: 'target-click', timing: 'after-target' },
            buttons: { next: { label: 'Next', clicksTarget: true } },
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

    it('on a target-click step with Next shown, pressing Next synthesizes a click on the target and moves on', async () => {
        const opener = testbed.appendAnchor('opener');
        const nativeClicks: Event[] = [];
        opener.addEventListener('click', (event) => nativeClicks.push(event));
        await testbed.service.start('next-clicks');

        testbed.renderer().press('next');

        expect(nativeClicks).toHaveLength(1);
        expect(shownTitle()).toBe('Result');
    });

    it('on a target-click step whose target is not in the DOM when Next is pressed, logs and stays on the step', async () => {
        // The target anchor is never appended. `clicksTarget: true` means Next *is* the click; without a target
        // there is nothing to click, so the engine warns and ignores Next rather than quietly advancing.
        const consoleWarn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
        await testbed.service.start('next-clicks-missing');

        testbed.renderer().press('next');

        expect(shownTitle()).toBe('Open it');
        expect(consoleWarn).toHaveBeenCalled();
        consoleWarn.mockRestore();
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

describe('TourRun Next onPress with anchor-appears', () => {
    const onPress = vi.fn();

    const SHORT_CIRCUIT_TOURS: TourDefinitionFactory[] = [
        tourOf('next-onpress-short-circuit', [
            {
                id: 'open',
                content: content('Open it'),
                // `requireTransition: true` means a pre-existing anchor does NOT auto-fire on arrival — the step
                // waits on Next. Pressing Next runs the button's `onPress` side effect once and then falls through
                // to a plain `moveOn`, since the anchor is already present.
                advance: { kind: 'anchor-appears', anchor: 'result', requireTransition: true },
                buttons: { next: { label: 'Next', onPress } },
            },
            { id: 'result', content: content('Result') },
        ]),
    ];

    let testbed: GuidedTourTestbed;

    beforeEach(() => {
        onPress.mockReset();
        testbed = setUpGuidedTourTestbed({ tours: SHORT_CIRCUIT_TOURS });
    });

    afterEach(() => testbed.cleanUp());

    it('runs the Next onPress and advances via moveOn when the anchor is already present at step entry', async () => {
        testbed.appendAnchor('result');
        await testbed.service.start('next-onpress-short-circuit');
        expect(testbed.renderer().view?.content.title).toBe('Open it');

        testbed.renderer().press('next');

        expect(onPress).toHaveBeenCalledTimes(1);
        expect(testbed.renderer().view?.content.title).toBe('Result');
    });
});
