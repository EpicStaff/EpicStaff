import { OverlayContainer, OverlayModule } from '@angular/cdk/overlay';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { LinkOverlayToModalDialogDirective } from './link-overlay-to-modal-dialog.directive';

@Component({
    imports: [OverlayModule, LinkOverlayToModalDialogDirective],
    template: `
        <div
            aria-modal="true"
            data-test="dialog"
        >
            <button
                cdkOverlayOrigin
                #origin="cdkOverlayOrigin"
            >
                Open
            </button>
            <ng-template
                cdkConnectedOverlay
                appLinkToModalDialog
                [cdkConnectedOverlayOrigin]="origin"
                [cdkConnectedOverlayOpen]="open()"
            >
                <div data-test="list">Options</div>
            </ng-template>
        </div>
    `,
})
class PickerInDialogHostComponent {
    readonly open = signal(false);
}

describe('LinkOverlayToModalDialogDirective', () => {
    let fixture: ComponentFixture<PickerInDialogHostComponent>;

    function setOpen(open: boolean): void {
        fixture.componentInstance.open.set(open);
        fixture.detectChanges();
    }

    function ownedIds(): string[] {
        const dialog = (fixture.nativeElement as HTMLElement).querySelector('[data-test="dialog"]')!;
        return (dialog.getAttribute('aria-owns') ?? '').split(' ').filter(Boolean);
    }

    function listPaneId(): string {
        const list = TestBed.inject(OverlayContainer).getContainerElement().querySelector('[data-test="list"]')!;
        return list.closest('.cdk-overlay-pane')!.id;
    }

    it('lists the open list in the dialog around its trigger, and takes it out when it closes', () => {
        fixture = TestBed.createComponent(PickerInDialogHostComponent);
        fixture.detectChanges();
        expect(ownedIds()).toEqual([]);

        setOpen(true);
        const paneId = listPaneId();
        expect(paneId).not.toBe('');
        expect(ownedIds()).toEqual([paneId]);

        setOpen(false);
        expect(ownedIds()).toEqual([]);

        // The CDK reuses the same overlay for the next opening.
        setOpen(true);
        expect(ownedIds()).toEqual([paneId]);
    });
});
