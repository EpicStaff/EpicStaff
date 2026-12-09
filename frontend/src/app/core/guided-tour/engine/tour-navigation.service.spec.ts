import { inject } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, Routes } from '@angular/router';
import { Observable, of, Subject, take, tap } from 'rxjs';

import { TourDefinition } from '../model/tour-definition';
import { GuidedTourTestbed, setUpGuidedTourTestbed } from '../testing/guided-tour-testing';

/** The section index redirects to its first tab through a guard, which makes the redirect a second navigation. */
const SECTION_URL = '/section';
const TAB_URL = '/section/tab';
/** A page with unsaved changes: leaving it runs a canDeactivate guard, like UnsavedChangesGuard on the real pages. */
const EDITOR_URL = '/editor';
const LINK_ANCHOR = 'section-link';

function navigatingTour(): TourDefinition {
    return {
        key: 'navigating',
        label: 'Navigating',
        icon: 'help',
        autoStart: 'manual',
        isAvailable: () => true,
        steps: [
            { id: 'intro', content: { title: 'Intro', body: [] } },
            {
                id: 'open',
                content: { title: 'Open the section', body: [] },
                target: { anchor: LINK_ANCHOR, side: 'right' },
                advance: { kind: 'navigation', url: TAB_URL, followNavigationsInto: SECTION_URL, onTargetClick: true },
            },
            { id: 'tab', content: { title: 'On the tab', body: [] }, routeScope: TAB_URL },
        ],
    };
}

describe('TourNavigation', () => {
    let testbed: GuidedTourTestbed;
    let router: Router;
    let link: HTMLElement;
    let editorHasUnsavedChanges: boolean;
    /** The user's answer in the unsaved-changes dialog: true leaves, false stays. Pending until a test answers. */
    let leaveEditorAnswer: Subject<boolean>;
    /** The unsaved-changes dialog. */
    let askToLeaveEditor: ReturnType<typeof vi.fn<() => Observable<boolean>>>;

    /** Like the real pages' canDeactivate: asks while there are unsaved changes; leaving discards them. */
    function canLeaveEditor(): Observable<boolean> {
        if (!editorHasUnsavedChanges) {
            return of(true);
        }
        return askToLeaveEditor().pipe(tap((isLeaving) => (editorHasUnsavedChanges = !isLeaving)));
    }

    function createRoutes(): Routes {
        return [
            {
                path: 'section',
                children: [
                    {
                        path: '',
                        pathMatch: 'full',
                        canActivate: [() => inject(Router).parseUrl(TAB_URL)],
                        children: [],
                    },
                    { path: 'tab', children: [] },
                ],
            },
            { path: 'editor', canDeactivate: [() => canLeaveEditor()], children: [] },
            { path: '**', children: [] },
        ];
    }

    beforeEach(() => {
        editorHasUnsavedChanges = true;
        leaveEditorAnswer = new Subject<boolean>();
        askToLeaveEditor = vi.fn(() => leaveEditorAnswer.pipe(take(1)));
        testbed = setUpGuidedTourTestbed({ tours: [navigatingTour], routes: createRoutes() });
        router = TestBed.inject(Router);
        link = testbed.appendAnchor(LINK_ANCHOR, { tagName: 'a' });
    });

    afterEach(() => testbed.cleanUp());

    function shownTitle(): string | undefined {
        return testbed.renderer().view?.content.title;
    }

    async function routerSettled(): Promise<void> {
        await vi.waitFor(() => expect(router.currentNavigation()).toBeNull());
    }

    /** Starts the tour from `url` and moves to its navigation step. */
    async function startOnNavigationStep(url: string): Promise<void> {
        await router.navigateByUrl(url);
        await testbed.service.start('navigating');
        testbed.renderer().press('next');
    }

    /**
     * Leaves the page with unsaved changes for the section, until the user is asked about them. `link` is a click on
     * the target in the order a browser runs it: the target's router link starts its navigation, the router gets as
     * far as it can (to the unsaved-changes dialog), and only then does the tour's document listener see the click.
     * `Next` is the popover's button.
     */
    async function leaveEditorUntilAsked(trigger: 'link' | 'Next'): Promise<void> {
        const timesAsked = askToLeaveEditor.mock.calls.length;
        if (trigger === 'link') {
            void router.navigateByUrl(SECTION_URL);
            await vi.waitFor(() => expect(askToLeaveEditor).toHaveBeenCalledTimes(timesAsked + 1));
            link.click();
        } else {
            testbed.renderer().press('next');
            await vi.waitFor(() => expect(askToLeaveEditor).toHaveBeenCalledTimes(timesAsked + 1));
        }
    }

    async function arriveOnTab(): Promise<void> {
        await startOnNavigationStep('/agents');
        testbed.renderer().press('next');
        await routerSettled();
        expect(router.url).toBe(TAB_URL);
        expect(shownTitle()).toBe('On the tab');
    }

    it.each(['link', 'Next'] as const)(
        'via the %s, respects the unsaved-changes prompt: stays on the step while the user stays, moves on once they leave',
        async (trigger) => {
            await startOnNavigationStep(EDITOR_URL);

            await leaveEditorUntilAsked(trigger);
            leaveEditorAnswer.next(false);
            await routerSettled();
            expect(router.url).toBe(EDITOR_URL);
            expect(askToLeaveEditor).toHaveBeenCalledTimes(1);
            expect(shownTitle()).toBe('Open the section');

            await leaveEditorUntilAsked(trigger);
            leaveEditorAnswer.next(true);
            await routerSettled();
            expect(router.url).toBe(TAB_URL);
            expect(askToLeaveEditor).toHaveBeenCalledTimes(2);
            expect(shownTitle()).toBe('On the tab');
            expect(testbed.progressStore.savedTourKeys).toEqual([]);
        }
    );

    it('ends the tour, saving it once, when the user leaves the route scope of a step', async () => {
        await startOnNavigationStep('/agents');
        testbed.renderer().press('next');
        await routerSettled();
        expect(shownTitle()).toBe('On the tab');

        await router.navigateByUrl(`${TAB_URL}?provider=openai#api-key`);
        expect(testbed.renderer().isDisposed).toBe(false);

        await router.navigateByUrl('/agents');
        await router.navigateByUrl('/other');

        expect(testbed.renderer().isDisposed).toBe(true);
        expect(testbed.progressStore.savedTourKeys).toEqual(['navigating']);
    });

    it.each<[exit: string, savedBefore: string[], endTour: () => void]>([
        ['stopped', [], () => testbed.service.stop()],
        ['closed', ['navigating'], () => testbed.renderer().press('close')],
    ])(
        'stops applying the route scope once the tour is %s, so the next run applies it afresh',
        async (_exit, savedBefore, endTour) => {
            await arriveOnTab();
            endTour();
            await router.navigateByUrl('/agents');
            expect(testbed.progressStore.savedTourKeys).toEqual(savedBefore);

            await arriveOnTab();
            await router.navigateByUrl('/agents');

            expect(testbed.renderer().isDisposed).toBe(true);
            expect(testbed.progressStore.savedTourKeys).toEqual([...savedBefore, 'navigating']);
        }
    );
});
