import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { SidebarSlideComponent } from '../sidebar-slide/sidebar-slide.component';
import { SidebarToggleButtonComponent } from './sidebar-toggle-button.component';

/** A page's sidebar: open, its header holds the toggle; closed, the main pane's header does. */
@Component({
    imports: [SidebarToggleButtonComponent],
    template: `
        @if (open()) {
            <aside>
                <app-sidebar-toggle-button
                    [expanded]="true"
                    (toggled)="open.set(false)"
                />
            </aside>
        } @else {
            <main>
                <app-sidebar-toggle-button
                    [expanded]="false"
                    (toggled)="open.set(true)"
                />
            </main>
        }
    `,
})
class PageWithSidebarComponent {
    readonly open = signal(true);
}

/** As the pages render it now: the sidebar, toggle included, stays mounted and slides out inert while closed;
 * the main pane's toggle stays too, with `shown` off while the sidebar is open. */
@Component({
    imports: [SidebarSlideComponent, SidebarToggleButtonComponent],
    template: `
        <app-sidebar-slide [open]="open()">
            <aside>
                <app-sidebar-toggle-button
                    [expanded]="open()"
                    (toggled)="open.set(false)"
                />
            </aside>
        </app-sidebar-slide>
        <main>
            <app-sidebar-toggle-button
                [expanded]="false"
                [shown]="!open()"
                (toggled)="open.set(true)"
            />
        </main>
    `,
})
class PageWithSlidingSidebarComponent {
    readonly open = signal(true);
}

function renderToggle(inputs: Record<string, unknown>): HTMLButtonElement {
    const fixture = TestBed.createComponent(SidebarToggleButtonComponent);
    for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
    fixture.detectChanges();
    return (fixture.nativeElement as HTMLElement).querySelector('button')!;
}

const toggleIn = (fixture: ComponentFixture<PageWithSidebarComponent>, place: 'aside' | 'main') =>
    (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`${place} button`);

describe('SidebarToggleButtonComponent', () => {
    it.each([
        [true, 'Hide sidebar', 'true'],
        [false, 'Show sidebar', 'false'],
    ])('with the sidebar open: %s, is named "%s" and aria-expanded %s', (expanded, name, ariaExpanded) => {
        const button = renderToggle({ expanded });

        expect([button.getAttribute('aria-label'), button.getAttribute('aria-expanded')]).toEqual([name, ariaExpanded]);
    });

    it('keeps its own name and has no aria-expanded in the sidenav', () => {
        const button = renderToggle({ variant: 'sidenav', label: 'Collapse navigation' });

        expect([button.getAttribute('aria-label'), button.hasAttribute('aria-expanded')]).toEqual([
            'Collapse navigation',
            false,
        ]);
    });

    it('renders no button while not shown, and leaves the focus where it is when asked to take it', () => {
        const fixture = TestBed.createComponent(SidebarToggleButtonComponent);
        fixture.componentRef.setInput('shown', false);
        fixture.detectChanges();
        const elsewhere = document.body.appendChild(document.createElement('input'));
        elsewhere.focus();

        fixture.componentInstance.focus();

        expect((fixture.nativeElement as HTMLElement).querySelector('button')).toBeNull();
        expect(document.activeElement).toBe(elsewhere);
        elsewhere.remove();
    });

    describe('focus handoff', () => {
        // jsdom has no checkVisibility; everything rendered here is visible.
        beforeEach(() => {
            HTMLElement.prototype.checkVisibility = () => true;
        });
        afterEach(() => {
            Reflect.deleteProperty(HTMLElement.prototype, 'checkVisibility');
        });

        function renderPage(): ComponentFixture<PageWithSidebarComponent> {
            const fixture = TestBed.createComponent(PageWithSidebarComponent);
            fixture.autoDetectChanges();
            return fixture;
        }

        it('moves the focus to the toggle in its new place after a click, both ways', async () => {
            const fixture = renderPage();

            toggleIn(fixture, 'aside')!.focus();
            toggleIn(fixture, 'aside')!.click();
            await fixture.whenStable();
            expect(document.activeElement).toBe(toggleIn(fixture, 'main'));

            toggleIn(fixture, 'main')!.click();
            await fixture.whenStable();
            expect(document.activeElement).toBe(toggleIn(fixture, 'aside'));
        });

        it('hands the focus to the main-pane toggle, not the one in the sidebar sliding out, and back', async () => {
            const fixture = TestBed.createComponent(PageWithSlidingSidebarComponent);
            fixture.autoDetectChanges();
            const toggleIn = (place: 'aside' | 'main') =>
                (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`${place} button`);

            toggleIn('aside')!.focus();
            toggleIn('aside')!.click();
            await fixture.whenStable();
            expect(document.activeElement).toBe(toggleIn('main'));

            toggleIn('main')!.click();
            await fixture.whenStable();
            expect(document.activeElement).toBe(toggleIn('aside'));
        });

        it('leaves the focus alone when the sidebar is opened another way', async () => {
            const fixture = renderPage();
            fixture.componentInstance.open.set(false);
            await fixture.whenStable();
            const elsewhere = document.body.appendChild(document.createElement('input'));
            elsewhere.focus();

            fixture.componentInstance.open.set(true);
            await fixture.whenStable();

            expect(document.activeElement).toBe(elsewhere);
            elsewhere.remove();
        });
    });
});
