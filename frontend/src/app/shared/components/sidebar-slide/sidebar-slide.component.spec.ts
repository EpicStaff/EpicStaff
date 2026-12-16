import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { SidebarSlideComponent } from './sidebar-slide.component';

@Component({
    imports: [SidebarSlideComponent],
    template: `<app-sidebar-slide [open]="open()"><input aria-label="Search" /></app-sidebar-slide>`,
})
class PageComponent {
    readonly open = signal(true);
}

// Closed, the sidebar keeps its content (and its state) but neither the focus nor a screen reader reaches it.
describe('SidebarSlideComponent', () => {
    it('makes a closed sidebar inert, keeping its content, and live again once open', () => {
        const fixture = TestBed.createComponent(PageComponent);
        fixture.detectChanges();
        const slide = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('app-sidebar-slide')!;
        const content = slide.querySelector('input');

        fixture.componentInstance.open.set(false);
        fixture.detectChanges();
        expect([slide.hasAttribute('inert'), slide.querySelector('input') === content]).toEqual([true, true]);

        fixture.componentInstance.open.set(true);
        fixture.detectChanges();
        expect([slide.hasAttribute('inert'), slide.querySelector('input') === content]).toEqual([false, true]);
    });
});
