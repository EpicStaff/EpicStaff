import { TestBed } from '@angular/core/testing';

import { DetailHeaderComponent } from './detail-header.component';

// Open, the explorer's header holds the sidebar toggle; closed, the detail pane's header does.
describe('DetailHeaderComponent sidebar toggle', () => {
    it.each([
        [true, []],
        [false, ['Show sidebar']],
    ])('with the sidebar open: %s, shows %j', (showSidebar, toggles) => {
        const fixture = TestBed.createComponent(DetailHeaderComponent);
        fixture.componentRef.setInput('showSidebar', showSidebar);
        fixture.detectChanges();
        let toggled = 0;
        fixture.componentInstance.toggleSidebar.subscribe(() => toggled++);

        const buttons = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
                'app-sidebar-toggle-button button'
            )
        );
        buttons.forEach((button) => button.click());

        expect(buttons.map((button) => button.getAttribute('aria-label'))).toEqual(toggles);
        expect(toggled).toBe(toggles.length);
    });
});
