import { Dialog } from '@angular/cdk/dialog';
import { DOCUMENT } from '@angular/common';
import { effect, inject, Injector, Signal, signal } from '@angular/core';
import { map, Observable, Observer, of, Subscription, switchMap, take } from 'rxjs';

import { tourAnchorSelector } from '../model/tour-anchor';
import { TourContent, TourFloatingPosition, TourSide } from '../model/tour-content';
import {
    TourButtonNext,
    TourContentContext,
    TourDefinition,
    TourNavigationAdvance,
    TourStep,
} from '../model/tour-definition';
import { TourIntent, TourProgress, TourRenderer, TourStepButtons } from '../renderer/tour-renderer';
import { isTourTargetVisible } from '../renderer/tour-target-visibility';
import { TourNavigation } from './tour-navigation.service';
import { anchorAppears, anchorClicks, resolveTourTarget } from './tour-target-resolver';

/**
 * `completed`: an explicit exit (Finish, Skip, close, leaving the route scope), saved as such. `stopped`: not saved
 * (stop(), or a step that failed to show).
 */
export type TourRunEnd = 'completed' | 'stopped';

const DEFAULT_SIDE: TourSide = 'bottom';
const DEFAULT_FLOATING: TourFloatingPosition = 'center';

/**
 * One run of a tour, from its first step until it ends: shows the steps on a renderer and moves between them on the
 * user's intents, clicks on targets, anchors appearing and navigations. Ends once, and then lets go of the renderer
 * and of everything it watched. Created in an injection context.
 *
 * Every way into the run (its start, the user's intents, what a step watches) is guarded: when a step fails to set up
 * or show (a definition's content function, the renderer, the DOM), or something it watches errors, the error is
 * logged and the run ends as stopped, rather than staying half-shown and blocking every other tour.
 */
export class TourRun {
    private readonly document = inject(DOCUMENT);
    private readonly dialog = inject(Dialog);
    private readonly navigation = inject(TourNavigation);
    // For effect() that tracks a step's enabledWhen signal — created in the run's injection context so the effect is
    // torn down with the surrounding environment.
    private readonly injector = inject(Injector);
    private readonly intentSubscription: Subscription;
    /** Everything the current step watches; closed when another step starts or the run ends. */
    private stepSubscriptions = new Subscription();
    private stepIndex = 0;
    /**
     * False while the current step waits for its target or for a dialog to close. The popover on screen meanwhile
     * belongs to the step the tour has left and is shown pending, so its Next and Back mean nothing; Skip, close and
     * Escape still act on it.
     */
    private isStepShown = false;
    /** The buttons of the popover on screen, which may be the left step's; null before the first step shows. */
    private buttonsOnScreen: TourStepButtons | null = null;
    /**
     * Captured onPress of the step's Next spec as resolved at show time. The step definition's own spec may be a
     * function; re-reading it on the intent could evaluate differently, so we freeze the handler alongside the label
     * the renderer is drawing.
     */
    private nextOnPress: (() => void) | null = null;
    private isEnded = false;
    /**
     * False until the first enterStep call lands. Used to gate step-lifecycle hooks: onLeave never fires for a step
     * the run never entered, and the second enter onwards fires onLeave of the previously-current step.
     */
    private hasEnteredAnyStep = false;
    /**
     * True while the next enterStep is triggered by Back. Consumed by watchAdvance so an `anchor-appears` watcher does
     * not fire on an anchor already present when we return (e.g. the embedder-selected marker is still there because
     * the embedder stays picked — firing would bounce the user back to the step they just left). Cleared after use.
     */
    private isEnteringViaBack = false;
    /**
     * The id of the step the run is currently on; null before start() and after end(). Updates on every enterStep —
     * callers (e.g. components that gate behavior during a tour step) can read this as a signal.
     */
    private readonly currentStepId = signal<string | null>(null);
    readonly stepId: Signal<string | null> = this.currentStepId.asReadonly();

    constructor(
        private readonly tour: TourDefinition,
        private readonly renderer: TourRenderer,
        private readonly onEnd: (end: TourRunEnd) => void
    ) {
        this.intentSubscription = renderer.intents.subscribe(this.guardedObserver((intent) => this.onIntent(intent)));
    }

    start(): void {
        this.enterStep(0);
    }

    /** Ends the run without saving it as completed. */
    stop(): void {
        this.end('stopped');
    }

    /**
     * Steps back as if the Back button were pressed. Used by code outside the engine (e.g. a facade tracking a modal
     * the step relies on) to undo an advance when its precondition disappears — pressing Cancel on a dialog the
     * tour spotlighted. No-op while the current step is still waiting for its target or a dialog to close, so the
     * Back it drives is always on the step the user sees.
     */
    requestBack(): void {
        if (this.isStepShown) {
            this.goBack();
        }
    }

    /**
     * Advances the step as if its own advance had fired. Used by code outside the engine (e.g. a facade reacting to a
     * dialog submission the step is spotlighting) when the natural advance would arrive too late or not at all. No-op
     * while the current step is still waiting for its target or a dialog to close, so the move is always from the step
     * the user sees.
     */
    requestNext(): void {
        if (this.isStepShown) {
            this.moveOn();
        }
    }

    private get currentStep(): TourStep {
        return this.tour.steps[this.stepIndex];
    }

    /**
     * Makes `index` the current step. Its route scope applies at once. It shows once its target has turned up (or
     * the wait for it is over) and no CDK dialog is open: the tour would otherwise cover the dialog and trap the user.
     * Meanwhile the step on screen is pending.
     */
    private enterStep(index: number): void {
        const previousStep = this.hasEnteredAnyStep ? this.tour.steps[this.stepIndex] : null;
        // onLeave of the previous step runs before stepIndex moves, so a throw fails the run on the step that threw.
        if (previousStep?.onLeave) {
            try {
                previousStep.onLeave();
            } catch (error: unknown) {
                this.fail(error);
                return;
            }
        }
        this.stepSubscriptions.unsubscribe();
        // Kept locally too: the step may move on while it is being set up, which closes these and opens new ones.
        const subscriptions = new Subscription();
        this.stepSubscriptions = subscriptions;
        const isLeavingShownStep = this.isStepShown;
        this.isStepShown = false;
        this.stepIndex = index;
        const step = this.tour.steps[index];
        this.currentStepId.set(step.id);
        this.hasEnteredAnyStep = true;

        this.guarded(() => {
            if (step.onEnter) {
                step.onEnter();
            }
            if (isLeavingShownStep) {
                this.renderer.setPending(true);
            }
            if (step.routeScope) {
                subscriptions.add(
                    this.navigation.leaves(step.routeScope).subscribe(this.guardedObserver(() => this.end('completed')))
                );
            }
            subscriptions.add(
                resolveTourTarget(this.document, step.target)
                    .pipe(switchMap((target) => this.waitForDialogIfNeeded(target).pipe(map(() => target))))
                    .subscribe(this.guardedObserver((target) => this.showStep(step, target, subscriptions)))
            );
        });
    }

    private showStep(step: TourStep, target: Element | null, subscriptions: Subscription): void {
        const showsTarget = target !== null && isTourTargetVisible(target);
        const content = !showsTarget && step.fallbackContent ? step.fallbackContent : contentOf(step, target);
        const buttons = this.buttonsOf(step);
        this.renderer.show({
            content,
            target,
            side: step.target?.side ?? DEFAULT_SIDE,
            floating: step.floating ?? DEFAULT_FLOATING,
            buttons,
            progress: this.progressOf(step),
            targetInteractive: step.target?.interactive ?? true,
        });
        this.isStepShown = true;
        this.buttonsOnScreen = buttons;
        this.watchAdvance(step, subscriptions);
        this.watchEnabledWhen(step, subscriptions);
    }

    /**
     * When the step's Next button has an `enabledWhen` predicate that reads signals, keeps the on-screen button in sync
     * with those signals: the initial value is already baked into the view that just rendered, so changes alone update
     * the renderer through setButtons (skipping a full re-show avoids re-announcing the step to screen readers).
     */
    private watchEnabledWhen(step: TourStep, subscriptions: Subscription): void {
        const nextSpec = step.buttons?.next;
        if (typeof nextSpec !== 'object' || !nextSpec || !('enabledWhen' in nextSpec) || !nextSpec.enabledWhen) {
            return;
        }
        const predicate = nextSpec.enabledWhen;
        let isFirstRun = true;
        const effectRef = effect(
            () => {
                const nextDisabled = !predicate();
                if (isFirstRun) {
                    isFirstRun = false;
                    return;
                }
                const previous = this.buttonsOnScreen;
                if (!previous || previous.nextDisabled === nextDisabled) {
                    return;
                }
                this.guarded(() => {
                    const updated: TourStepButtons = { ...previous, nextDisabled };
                    this.buttonsOnScreen = updated;
                    this.renderer.setButtons(updated);
                });
            },
            { injector: this.injector }
        );
        subscriptions.add(() => effectRef.destroy());
    }

    private watchAdvance(step: TourStep, subscriptions: Subscription): void {
        const advance = step.advance;
        const anchor = step.target?.anchor;
        const enteredViaBack = this.isEnteringViaBack;
        this.isEnteringViaBack = false;
        if (advance?.kind === 'target-click') {
            // `advance.anchor` lets a step spotlight a container while scoping the click-advance to a child inside it
            // (e.g. a dialog whose only Start button actually moves the tour forward). Falls back to the target anchor.
            const clickAnchor = advance.anchor ?? anchor;
            if (clickAnchor) {
                subscriptions.add(
                    anchorClicks(this.document, clickAnchor, advance.timing).subscribe(
                        this.guardedObserver(() => this.moveOn())
                    )
                );
            }
        } else if (advance?.kind === 'anchor-appears') {
            const skipInitial = enteredViaBack || advance.requireTransition === true;
            subscriptions.add(
                anchorAppears(this.document, advance.anchor, { skipInitial }).subscribe(
                    this.guardedObserver(() => this.moveOn())
                )
            );
        } else if (advance?.kind === 'navigation' && advance.onTargetClick && anchor) {
            // After the target's own handlers: its router link has started the navigation the tour then follows.
            subscriptions.add(
                anchorClicks(this.document, anchor, 'after-target').subscribe(
                    this.guardedObserver(() => this.navigate(advance))
                )
            );
        }
    }

    private onIntent(intent: TourIntent): void {
        switch (intent) {
            case 'next':
                if (!this.isStepShown) {
                    return;
                }
                if (this.buttonsOnScreen?.nextDisabled) {
                    return;
                }
                if (this.buttonsOnScreen?.nextProxiesTarget) {
                    this.proxyNextToTarget();
                } else {
                    // onPress runs inside the same guarded scope as the advance that follows it: a throw fails the run
                    // without leaving the user on a half-advanced step. navigate/jumpToResolvedStep guard themselves,
                    // but moveOn does not — the shared guard covers both.
                    const onPress = this.nextOnPress;
                    this.guarded(() => {
                        onPress?.();
                        if (this.currentStep.advance?.kind === 'navigation') {
                            this.navigate(this.currentStep.advance);
                        } else if (this.currentStep.advance?.kind === 'goto') {
                            this.jumpToResolvedStep(this.currentStep.advance.resolve);
                        } else {
                            this.moveOn();
                        }
                    });
                }
                return;
            case 'back':
                if (this.isStepShown) {
                    this.goBack();
                }
                return;
            case 'skip':
            case 'close':
                this.end('completed');
                return;
            case 'skip-to':
                this.skipTo();
                return;
            case 'escape':
                // Only where the close button is on screen: Escape stands in for it, never adds an exit of its own.
                if (this.tour.closeOnEscape && this.buttonsOnScreen?.close) {
                    this.end('completed');
                }
                return;
        }
    }

    /** To the next step; past the last one, the tour is finished. */
    private moveOn(): void {
        if (this.stepIndex === this.tour.steps.length - 1) {
            this.end('completed');
        } else {
            this.enterStep(this.stepIndex + 1);
        }
    }

    private goBack(): void {
        const back = this.currentStep.back;
        const toStep = back?.toStep;
        const index = toStep ? this.tour.steps.findIndex((step) => step.id === toStep) : this.stepIndex - 1;
        if (index < 0) {
            return;
        }
        this.guarded(() => {
            back?.onPress?.();
            this.isEnteringViaBack = true;
            this.enterStep(index);
        });
    }

    private proxyNextToTarget(): void {
        const anchor = this.currentStep.target?.anchor;
        if (!anchor) {
            return;
        }
        this.guarded(() => {
            const target = this.document.querySelector(tourAnchorSelector(anchor));
            if (target instanceof HTMLElement) {
                target.click();
            } else {
                console.warn(
                    `[GuidedTour] Tour "${this.tour.key}" step "${this.currentStep.id}" has clicksTarget set but anchor "${anchor}" was not found; ignoring Next.`
                );
            }
        });
    }

    private jumpToResolvedStep(resolve: () => string): void {
        this.guarded(() => {
            const id = resolve();
            const index = this.tour.steps.findIndex((step) => step.id === id);
            if (index < 0) {
                this.fail(new Error(`goto target "${id}" not found`));
                return;
            }
            this.enterStep(index);
        });
    }

    private skipTo(): void {
        if (!this.isStepShown) {
            return;
        }
        const skipTo = this.currentStep.buttons?.skipTo;
        if (!skipTo) {
            return;
        }
        this.guarded(() => {
            skipTo.onPress?.();
            const index = this.tour.steps.findIndex((step) => step.id === skipTo.toStep);
            if (index < 0) {
                this.fail(new Error(`skipTo target "${skipTo.toStep}" not found`));
                return;
            }
            this.enterStep(index);
        });
    }

    /**
     * Pressing Next again while a navigation is on its way follows that navigation (see TourNavigation.arriveAt), so the
     * page is not asked twice; the first arrival moves on and leaving the step drops the other waits.
     */
    private navigate(advance: TourNavigationAdvance): void {
        const subscriptions = this.stepSubscriptions;
        this.guarded(() =>
            subscriptions.add(
                this.navigation
                    .arriveAt(advance.url, advance.followNavigationsInto)
                    .subscribe(this.guardedObserver(() => this.moveOn()))
            )
        );
    }

    /** Lets go of everything, and reports the end even when the renderer fails to clean up. */
    private end(end: TourRunEnd): void {
        if (this.isEnded) {
            return;
        }
        if (this.hasEnteredAnyStep) {
            try {
                this.currentStep.onLeave?.();
            } catch (error: unknown) {
                // An onLeave throw during end: log it and keep tearing the run down — the end is already decided and
                // leaving half-cleaned up would strand the renderer and block every other tour.
                console.error(
                    `[GuidedTour] Tour "${this.tour.key}" step "${this.currentStep.id}" onLeave threw during end:`,
                    error
                );
                end = 'stopped';
            }
        }
        this.isEnded = true;
        this.currentStepId.set(null);
        this.stepSubscriptions.unsubscribe();
        this.intentSubscription.unsubscribe();
        try {
            this.renderer.dispose();
        } finally {
            this.onEnd(end);
        }
    }

    /** Runs `action`; when it throws, the run fails. */
    private guarded(action: () => void): void {
        try {
            action();
        } catch (error: unknown) {
            this.fail(error);
        }
    }

    /**
     * For everything the run subscribes to: `next` runs guarded, and an error ends the run like a throw would, instead of
     * going unhandled while the run stays open.
     */
    private guardedObserver<Value>(next: (value: Value) => void): Partial<Observer<Value>> {
        return {
            next: (value) => this.guarded(() => next(value)),
            error: (error: unknown) => this.fail(error),
        };
    }

    /** Logs `error` and ends the run as stopped, not saved. */
    private fail(error: unknown): void {
        console.error(
            `[GuidedTour] Tour "${this.tour.key}" failed on step "${this.currentStep.id}" and was stopped:`,
            error
        );
        this.end('stopped');
    }

    /**
     * Emits once the step may show. A step whose target lives inside a CDK overlay (the open dialog) shows at once — the
     * tour is meant to point into that dialog and raises itself above it. Every other step waits for all dialogs to
     * close: the tour would otherwise cover a dialog it does not point at (e.g. one opened by the user meanwhile) and
     * trap the user.
     */
    private waitForDialogIfNeeded(target: Element | null): Observable<void> {
        if (target?.closest('.cdk-overlay-pane')) {
            return of(undefined);
        }
        return this.dialog.afterAllClosed.pipe(take(1));
    }

    private buttonsOf(step: TourStep): TourStepButtons {
        const index = this.tour.steps.indexOf(step);
        const isLast = index === this.tour.steps.length - 1;
        const buttons = step.buttons ?? {};
        // The function form is resolved once per step show; a throw fails the run through the guarded enterStep path.
        const rawNextSpec = buttons.next;
        const nextSpec: TourButtonNext | undefined = typeof rawNextSpec === 'function' ? rawNextSpec() : rawNextSpec;
        let next: string | false;
        let nextProxiesTarget = false;
        let nextDisabled = false;
        this.nextOnPress = null;
        if (nextSpec === undefined) {
            next = isLast ? 'Finish' : 'Next';
        } else if (typeof nextSpec === 'object') {
            next = nextSpec.label;
            if ('clicksTarget' in nextSpec) {
                nextProxiesTarget = nextSpec.clicksTarget;
            } else if ('onPress' in nextSpec) {
                this.nextOnPress = nextSpec.onPress;
                if (nextSpec.enabledWhen) {
                    // The predicate is called here, inside the guarded enterStep path, so a throw fails the run.
                    nextDisabled = !nextSpec.enabledWhen();
                }
            } else {
                // enabledWhen-only variant: Next is a visual affordance disabled until the predicate turns true.
                nextDisabled = !nextSpec.enabledWhen();
            }
        } else {
            next = nextSpec;
        }
        return {
            next,
            nextProxiesTarget,
            nextDisabled,
            back: index === 0 ? false : (buttons.back ?? 'Back'),
            skip: buttons.skip ?? false,
            skipTo: buttons.skipTo?.label ?? false,
            skipToPrimary: buttons.skipTo?.primary ?? false,
            close: buttons.close ?? true,
        };
    }

    private progressOf(step: TourStep): TourProgress | null {
        if (!step.showProgress) {
            return null;
        }
        const counted = this.tour.steps.filter((candidate) => candidate.showProgress);
        return { current: counted.indexOf(step) + 1, total: counted.length };
    }
}

/** The step's content; a content function reads only the target's attributes, never the element itself. */
function contentOf(step: TourStep, target: Element | null): TourContent {
    if (typeof step.content !== 'function') {
        return step.content;
    }
    const context: TourContentContext = { targetAttribute: (name) => target?.getAttribute(name) ?? null };
    return step.content(context);
}
