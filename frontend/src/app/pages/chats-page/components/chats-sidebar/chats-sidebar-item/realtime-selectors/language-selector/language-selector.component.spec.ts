import { InteractivityChecker } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { ApplicationRef, Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { dialogShellConfig } from '@shared/components';
import { Language } from '@shared/constants';

import { LanguageSelectorComponent } from './language-selector.component';

const LANGUAGES: Language[] = [
    { id: null, name: 'Auto' },
    { id: 'en', name: 'English' },
    { id: 'uk', name: 'Ukrainian' },
];

@Component({
    imports: [LanguageSelectorComponent],
    template: `<app-language-selector
        [languages]="languages"
        [selectedLanguage]="selected"
        (languageChange)="picked.push($event)"
    />`,
})
class LanguageSelectorHostComponent {
    languages = LANGUAGES;
    selected: string | null = 'en';
    picked: (string | null)[] = [];
}

/** Escape as a browser sends it: the CDK dialog reads `keyCode`, the list reads `key`. */
function pressEscape(): void {
    document.body.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true, cancelable: true })
    );
    TestBed.inject(ApplicationRef).tick();
}

function trigger(): HTMLButtonElement {
    return document.querySelector<HTMLButtonElement>('app-language-selector button[aria-expanded]')!;
}

function options(): HTMLButtonElement[] {
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    return Array.from(overlay.querySelectorAll<HTMLButtonElement>('[role="option"]'));
}

function option(name: string): HTMLButtonElement {
    return options().find((button) => button.textContent!.trim() === name)!;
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

describe('LanguageSelectorComponent', () => {
    let fixture: ComponentFixture<LanguageSelectorHostComponent>;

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

    function render(): LanguageSelectorHostComponent {
        fixture = TestBed.createComponent(LanguageSelectorHostComponent);
        fixture.autoDetectChanges();
        return fixture.componentInstance;
    }

    it('puts the focus on the selected language when the list opens', async () => {
        render();

        openList();
        await fixture.whenStable();

        expect(document.activeElement).toBe(option('English'));
    });

    // Auto is stored as null, not as a language id.
    it.each([
        { name: 'Ukrainian', emitted: 'uk' },
        { name: 'Auto', emitted: null },
    ])(
        'emits $emitted for $name, shows it on the trigger, closes the list and gives the focus back to the trigger',
        ({ name, emitted }) => {
            const host = render();
            openList();

            // A real click focuses the option first.
            option(name).focus();
            option(name).click();
            TestBed.inject(ApplicationRef).tick();

            expect(host.picked).toEqual([emitted]);
            expect(trigger().textContent).toContain(name);
            expectClosed();
            expect(document.activeElement).toBe(trigger());
        }
    );

    it('closes the list on a click outside it and gives the focus back to the trigger', async () => {
        render();
        openList();
        await fixture.whenStable();

        clickBackdrop();

        expectClosed();
        expect(document.activeElement).toBe(trigger());
    });

    // The trigger toggles: its click must not close the list and reopen it at once.
    it('closes the open list on a click on the trigger', () => {
        render();
        openList();
        expect(options()).toHaveLength(3);

        trigger().click();
        TestBed.inject(ApplicationRef).tick();

        expectClosed();
    });

    it('closes only the list on Escape, leaving the dialog around it open, and gives the focus back to the trigger', async () => {
        const dialogRef = TestBed.inject(Dialog).open(LanguageSelectorHostComponent, dialogShellConfig());
        const closed = vi.fn();
        dialogRef.closed.subscribe(closed);
        TestBed.inject(ApplicationRef).tick();
        openList();
        await TestBed.inject(ApplicationRef).whenStable();
        expect(options()).toHaveLength(3);

        pressEscape();

        expectClosed();
        expect(closed).not.toHaveBeenCalled();
        expect(document.activeElement).toBe(trigger());
        expect(dialogRef.componentInstance!.picked).toEqual([]);
    });
});
