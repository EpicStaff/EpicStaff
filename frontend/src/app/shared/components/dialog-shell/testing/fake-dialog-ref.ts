import { DialogRef } from '@angular/cdk/dialog';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

/** A stand-in for the CDK `DialogRef` a dialog on `app-dialog-shell` gets in a spec. */
export interface FakeDialogRef<R = unknown> {
    close: Mock<(result?: R, options?: unknown) => void>;
    disableClose: boolean;
    keydownEvents: Subject<KeyboardEvent>;
    backdropClick: Subject<MouseEvent>;
    config: { ariaLabelledBy?: string | null };
}

/** `disableClose: true` stands for an opener that passed it, so the dialog closes itself. */
export function createFakeDialogRef<R = unknown>(
    overrides: { disableClose?: boolean; ariaLabelledBy?: string } = {}
): FakeDialogRef<R> {
    return {
        close: vi.fn(),
        disableClose: overrides.disableClose ?? false,
        keydownEvents: new Subject<KeyboardEvent>(),
        backdropClick: new Subject<MouseEvent>(),
        config: { ariaLabelledBy: overrides.ariaLabelledBy ?? null },
    };
}

export function provideFakeDialogRef(fake: FakeDialogRef = createFakeDialogRef()) {
    return { provide: DialogRef, useValue: fake };
}

/** Esc as CDK hands it on: cancelable, so a control that took it can mark it handled. */
export function pressEscape(fake: FakeDialogRef, init: KeyboardEventInit = {}): KeyboardEvent {
    const event = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, ...init });
    fake.keydownEvents.next(event);
    return event;
}

export function clickBackdrop(fake: FakeDialogRef): void {
    fake.backdropClick.next(new MouseEvent('click'));
}

/** Results only: Esc and the backdrop also pass a focus origin. */
export function closeResults(close: { mock: { calls: readonly (readonly unknown[])[] } }): unknown[] {
    return close.mock.calls.map(([result]) => result);
}
