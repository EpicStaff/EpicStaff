import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, Routes } from '@angular/router';
import { Observable, of, Subject, take, tap } from 'rxjs';

import { SETTINGS_QUICKSTART_URL, SETTINGS_URL, settingsIndexGuard } from '../../core/guards/settings.guard';
import { tourAnchorSelector } from '../../core/guided-tour';
import { TourIntent } from '../../core/guided-tour/renderer/tour-renderer';
import { GuidedTourTestbed, setUpGuidedTourTestbed } from '../../core/guided-tour/testing/guided-tour-testing';
import { PermissionsService } from '../../services/auth/permissions.service';
import { createQuickStartTour, QUICK_START_TOUR_KEY } from './quick-start-tour.definition';
import { QUICK_START_RESULT_STATUS_ATTRIBUTE, QUICK_START_TOUR_ANCHORS } from './quick-start-tour-anchors';

/** A page with unsaved changes: leaving it asks the user (canDeactivate) until they choose to leave. */
const EDITOR_URL = '/editor';

describe('Quick Start tour definition', () => {
    let testbed: GuidedTourTestbed;
    let router: Router;
    let canOpenSettings: WritableSignal<boolean>;
    let canApplyQuickstart: WritableSignal<boolean>;
    let editorHasUnsavedChanges: boolean;
    /** The user's answer in the unsaved-changes dialog: true leaves, false stays. Pending until a test answers. */
    let leaveEditorAnswer: Subject<boolean>;
    let askToLeaveEditor: ReturnType<typeof vi.fn<() => Observable<boolean>>>;

    /** Like the real pages: once the user chose to leave, the changes are discarded and the page lets go. */
    function canLeaveEditor(): Observable<boolean> {
        if (!editorHasUnsavedChanges) {
            return of(true);
        }
        return askToLeaveEditor().pipe(tap((isLeaving) => (editorHasUnsavedChanges = !isLeaving)));
    }

    function createRoutes(): Routes {
        return [
            {
                path: 'settings',
                children: [
                    // The real index redirect, through a guard, as in the app.
                    { path: '', pathMatch: 'full', canActivate: [settingsIndexGuard], children: [] },
                    { path: 'quickstart', children: [] },
                ],
            },
            { path: 'editor', canDeactivate: [() => canLeaveEditor()], children: [] },
            { path: '**', children: [] },
        ];
    }

    beforeEach(() => {
        canOpenSettings = signal(true);
        canApplyQuickstart = signal(true);
        editorHasUnsavedChanges = true;
        leaveEditorAnswer = new Subject<boolean>();
        askToLeaveEditor = vi.fn(() => leaveEditorAnswer.pipe(take(1)));
        testbed = setUpGuidedTourTestbed({
            tours: [createQuickStartTour],
            routes: createRoutes(),
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: () => true,
                        canOpenConfigureModelsDialog: () => canOpenSettings(),
                        canApplyQuickstart: () => canApplyQuickstart(),
                    },
                },
            ],
        });
        router = TestBed.inject(Router);
    });

    afterEach(() => testbed.cleanUp());

    function press(...intents: TourIntent[]): void {
        intents.forEach((intent) => testbed.renderer().press(intent));
    }

    function clickAnchor(anchor: string): void {
        document.querySelector<HTMLElement>(tourAnchorSelector(anchor))?.click();
    }

    async function routerSettled(): Promise<void> {
        await vi.waitFor(() => expect(router.currentNavigation()).toBeNull());
    }

    it('is available only to a user who can both open Settings and apply Quickstart', () => {
        const isAvailable = () => testbed.service.replayableTours().some((tour) => tour.key === 'quick-start');
        expect(isAvailable()).toBe(true);

        canOpenSettings.set(false);
        expect(isAvailable()).toBe(false);

        canOpenSettings.set(true);
        canApplyQuickstart.set(false);
        expect(isAvailable()).toBe(false);
    });

    it('Open Settings follows the Settings link the user clicked, so the unsaved-changes prompt asks only once', async () => {
        const icon = testbed.appendAnchor(QUICK_START_TOUR_ANCHORS.sidenavSettings);
        testbed.appendAnchor(QUICK_START_TOUR_ANCHORS.quickstartTab);
        await router.navigateByUrl(EDITOR_URL);
        await testbed.service.start(QUICK_START_TOUR_KEY);
        press('next');

        // A real click: the icon's router link navigates first, up to the unsaved-changes question.
        void router.navigateByUrl(SETTINGS_URL);
        await vi.waitFor(() => expect(askToLeaveEditor).toHaveBeenCalledTimes(1));
        icon.click();
        leaveEditorAnswer.next(true);
        await routerSettled();

        expect(router.url).toBe(SETTINGS_QUICKSTART_URL);
        expect(askToLeaveEditor).toHaveBeenCalledTimes(1);
    });

    it('finishes before a button in the result card handles its click (its confirm dialog must be usable)', async () => {
        testbed.appendAnchor(QUICK_START_TOUR_ANCHORS.quickstartTab);
        testbed.appendAnchor(QUICK_START_TOUR_ANCHORS.quickstartProvider);
        testbed.appendAnchor(QUICK_START_TOUR_ANCHORS.quickstartProviderList);
        testbed.appendAnchor(QUICK_START_TOUR_ANCHORS.quickstartApiKey);
        testbed.appendAnchor(QUICK_START_TOUR_ANCHORS.quickstartActivate);
        await router.navigateByUrl(SETTINGS_QUICKSTART_URL);
        await testbed.service.start(QUICK_START_TOUR_KEY);
        press('next', 'next', 'next');
        clickAnchor(QUICK_START_TOUR_ANCHORS.quickstartProvider);
        clickAnchor(QUICK_START_TOUR_ANCHORS.quickstartProviderList);
        press('next');
        expect(testbed.renderer().view?.content.title).toBe('Activate');

        const card = testbed.appendAnchor(QUICK_START_TOUR_ANCHORS.quickstartResult);
        card.setAttribute(QUICK_START_RESULT_STATUS_ATTRIBUTE, 'updated');
        const updateButton = card.appendChild(document.createElement('button'));
        const tourEndedBeforeHandler = vi.fn();
        updateButton.addEventListener('click', () => tourEndedBeforeHandler(testbed.renderer().isDisposed));
        // Lets the MutationObserver see the result card.
        await Promise.resolve();
        await Promise.resolve();

        updateButton.click();

        expect(tourEndedBeforeHandler).toHaveBeenCalledWith(true);
        expect(testbed.progressStore.savedTourKeys).toEqual(['quick-start']);
    });
});
