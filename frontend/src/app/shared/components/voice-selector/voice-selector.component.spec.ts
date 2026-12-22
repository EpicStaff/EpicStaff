import { InteractivityChecker } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { ApplicationRef, Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { RealtimeVoice } from '@shared/services';

import { dialogShellConfig } from '../dialog-shell/dialog-shell.config';
import { VoiceSelectorComponent } from './voice-selector.component';

const VOICES: RealtimeVoice[] = [
    { id: 'marin', name: 'Marin' },
    { id: 'cedar', name: 'Cedar' },
    { id: 'alloy', name: 'Alloy' },
];

@Component({
    imports: [VoiceSelectorComponent],
    template: `<app-voice-selector
        [voices]="voices"
        [(selectedVoice)]="selected"
        (voiceChange)="picked.push($event)"
    />`,
})
class VoiceSelectorHostComponent {
    voices = VOICES;
    selected = 'cedar';
    picked: string[] = [];
}

/** Escape as a browser sends it: the CDK dialog reads `keyCode`, the list reads `key`. */
function pressEscape(): void {
    document.body.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true, cancelable: true })
    );
    TestBed.inject(ApplicationRef).tick();
}

function trigger(): HTMLButtonElement {
    return document.querySelector<HTMLButtonElement>('app-voice-selector button[aria-expanded]')!;
}

function options(): HTMLButtonElement[] {
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    return Array.from(overlay.querySelectorAll<HTMLButtonElement>('.dropdown-menu button'));
}

function option(name: string): HTMLButtonElement {
    return options().find((button) => button.querySelector('.dropdown-item__name')!.textContent!.trim() === name)!;
}

/** A click outside the open list lands on its transparent backdrop; pressing it takes the focus off the list first. */
function clickBackdrop(): void {
    (document.activeElement as HTMLElement | null)?.blur();
    TestBed.inject(OverlayContainer).getContainerElement().querySelector<HTMLElement>('.cdk-overlay-backdrop')!.click();
    TestBed.inject(ApplicationRef).tick();
}

/** A real click focuses the button first; the list hands the focus back to whatever had it. */
function openList(): void {
    trigger().focus();
    trigger().click();
    TestBed.inject(ApplicationRef).tick();
}

function expectClosed(): void {
    expect(trigger().getAttribute('aria-expanded')).toBe('false');
    expect(options()).toEqual([]);
}

describe('VoiceSelectorComponent', () => {
    let fixture: ComponentFixture<VoiceSelectorHostComponent>;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                // jsdom lays nothing out, so the CDK would take every option for hidden and refuse to focus it.
                {
                    provide: InteractivityChecker,
                    useFactory: () => Object.assign(new InteractivityChecker(), { isVisible: () => true }),
                },
            ],
        });
    });

    afterEach(() => TestBed.inject(Dialog).closeAll());

    function render(): VoiceSelectorHostComponent {
        fixture = TestBed.createComponent(VoiceSelectorHostComponent);
        fixture.autoDetectChanges();
        return fixture.componentInstance;
    }

    it('puts the focus on the selected voice when the list opens', async () => {
        render();

        openList();
        await fixture.whenStable();

        expect(document.activeElement).toBe(option('Cedar'));
    });

    it('emits the picked voice id, shows it on the trigger, closes the list and gives the focus back to the trigger', () => {
        const host = render();
        openList();

        // A real click focuses the option first.
        option('Alloy').focus();
        option('Alloy').click();
        TestBed.inject(ApplicationRef).tick();

        expect(host.picked).toEqual(['alloy']);
        expect(host.selected).toBe('alloy');
        expect(trigger().textContent).toContain('Alloy');
        expectClosed();
        expect(document.activeElement).toBe(trigger());
    });

    it('closes the list on a click outside it and gives the focus back to the trigger', async () => {
        render();
        openList();
        await fixture.whenStable();

        clickBackdrop();

        expectClosed();
        expect(document.activeElement).toBe(trigger());
    });

    it('points the trigger at the list it controls only while the list is open', () => {
        render();
        expect(trigger().hasAttribute('aria-controls')).toBe(false);

        openList();
        const list = TestBed.inject(OverlayContainer).getContainerElement().querySelector('.dropdown-menu')!;
        expect(list.id).not.toBe('');
        expect(trigger().getAttribute('aria-controls')).toBe(list.id);

        clickBackdrop();
        expect(trigger().hasAttribute('aria-controls')).toBe(false);
    });

    // The trigger toggles: its click must not close the list and reopen it at once.
    it('closes the open list on a click on the trigger', () => {
        render();
        openList();
        expect(options()).toHaveLength(4);

        trigger().click();
        TestBed.inject(ApplicationRef).tick();

        expectClosed();
    });

    it('closes only the list on Escape, leaving the dialog around it open, and gives the focus back to the trigger', async () => {
        const dialogRef = TestBed.inject(Dialog).open(VoiceSelectorHostComponent, dialogShellConfig());
        const closed = vi.fn();
        dialogRef.closed.subscribe(closed);
        TestBed.inject(ApplicationRef).tick();
        openList();
        await TestBed.inject(ApplicationRef).whenStable();
        expect(options()).toHaveLength(4);

        pressEscape();

        expectClosed();
        expect(closed).not.toHaveBeenCalled();
        expect(document.activeElement).toBe(trigger());
        expect(dialogRef.componentInstance!.picked).toEqual([]);
    });
});
