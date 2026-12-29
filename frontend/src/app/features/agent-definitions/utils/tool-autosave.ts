import { DestroyRef, signal } from '@angular/core';
import { AbstractControl } from '@angular/forms';
import { defer, Observable, of } from 'rxjs';
import { filter, switchMap, take } from 'rxjs/operators';

import { ToolSaveOutcome } from '../../tools/models/tool-save-outcome.model';

/** What the tool pane's save status shows: nothing yet, a save under way, the last save stored, or edits not saved. */
export type ToolAutosaveStatus = 'idle' | 'saving' | 'saved' | 'invalid' | 'failed' | 'declined';

export interface ToolAutosaveOptions {
    /** A read-only tool (built-in, or no Update permission) is never saved. */
    readOnly: () => boolean;
    /** The editor's state as it would be saved now. */
    snapshot: () => string;
    /** The state the server holds, comparable with `snapshot()`. */
    savedSnapshot: () => string;
    /** The name field: `snapshot()` has the stored name while this one is invalid or still being checked. */
    name: () => AbstractControl;
    /** Whether the typed name differs from the stored one. */
    nameChanged: () => boolean;
    /**
     * Sends a save of the current state; false, and nothing sent, when the form can't be saved as it is. A save that
     * was sent reports back through `settle()`.
     */
    start: () => boolean;
}

/**
 * Autosave for a tool editor pane: debounced and immediate triggers, one request at a time (edits made meanwhile are
 * saved once it ends), and `flush()` for leaving the tool. Edits the user declined to confirm are not sent again until
 * they change.
 */
export class ToolAutosave {
    readonly status = signal<ToolAutosaveStatus>('idle');

    private timer: ReturnType<typeof setTimeout> | null = null;
    private inFlight = false;
    private queued = false;
    private held = false;
    private declinedSnapshot: string | null = null;
    private waiters: ((saved: boolean) => void)[] = [];

    constructor(
        private readonly options: ToolAutosaveOptions,
        destroyRef: DestroyRef
    ) {
        destroyRef.onDestroy(() => this.cancelTimer());
    }

    /** Saves once nothing has changed for `delayMs`. */
    schedule(delayMs: number): void {
        if (this.held) return;
        this.cancelTimer();
        this.timer = setTimeout(() => {
            this.timer = null;
            this.run();
        }, delayMs);
    }

    saveNow(): void {
        this.cancelTimer();
        if (!this.held) this.run();
    }

    /** Held while a dialog about leaving is open: it takes the focus, and that blur must not save behind it. */
    hold(held: boolean): void {
        this.held = held;
    }

    /** Whether leaving now would lose something: a save under way, unsent edits, or a name not stored yet. */
    hasUnsavedEdits(): boolean {
        return (
            this.inFlight ||
            (!this.options.readOnly() &&
                (this.options.snapshot() !== this.options.savedSnapshot() || this.options.nameChanged()))
        );
    }

    /**
     * Saves what is pending; true once everything is stored, false when something could not be saved. A name still
     * being checked is waited for, also one typed while this saves.
     */
    flush(): Observable<boolean> {
        return defer(() => this.nameChecked()).pipe(
            switchMap(() => this.savePending()),
            switchMap((saved) => (this.options.name().pending ? this.flush() : of(saved)))
        );
    }

    private nameChecked(): Observable<unknown> {
        const name = this.options.name();
        if (!name.pending) return of(null);
        return name.statusChanges.pipe(
            filter(() => !name.pending),
            take(1)
        );
    }

    private savePending(): Observable<boolean> {
        this.cancelTimer();
        return new Observable<boolean>((subscriber) => {
            const done = (saved: boolean) => {
                subscriber.next(saved);
                subscriber.complete();
            };
            if (!this.hasUnsavedEdits()) {
                done(true);
                return;
            }
            this.waiters.push(done);
            if (!this.inFlight) this.run();
            return () => {
                this.waiters = this.waiters.filter((waiter) => waiter !== done);
            };
        });
    }

    /** Called by the editor when the save `start()` sent has ended. */
    settle(outcome: ToolSaveOutcome): void {
        this.inFlight = false;
        if (outcome === 'saved') {
            this.status.set(this.isNameRefused() ? 'invalid' : 'saved');
            if (this.queued || this.waiters.length > 0) {
                this.queued = false;
                this.run();
            }
            return;
        }
        this.queued = false;
        if (outcome === 'declined') this.declinedSnapshot = this.options.snapshot();
        this.status.set(outcome);
        this.resolveWaiters(false);
    }

    private run(): void {
        if (this.inFlight) {
            this.queued = true;
            return;
        }
        if (this.options.readOnly()) {
            this.resolveWaiters(true);
            return;
        }
        const snapshot = this.options.snapshot();
        if (snapshot === this.options.savedSnapshot()) {
            this.declinedSnapshot = null;
            if (this.isNameRefused()) this.status.set('invalid');
            // The edits that were not saved were undone.
            else if (this.status() !== 'saved') this.status.set('idle');
            this.resolveWaiters(!this.options.nameChanged());
            return;
        }
        if (snapshot === this.declinedSnapshot) {
            this.resolveWaiters(false);
            return;
        }
        this.declinedSnapshot = null;
        if (!this.options.start()) {
            this.status.set('invalid');
            this.resolveWaiters(false);
            return;
        }
        this.inFlight = true;
        this.status.set('saving');
    }

    private isNameRefused(): boolean {
        return this.options.name().invalid && this.options.nameChanged();
    }

    private resolveWaiters(saved: boolean): void {
        const waiters = this.waiters;
        this.waiters = [];
        waiters.forEach((waiter) => waiter(saved));
    }

    private cancelTimer(): void {
        if (this.timer !== null) clearTimeout(this.timer);
        this.timer = null;
    }
}
