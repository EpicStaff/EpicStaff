import { Component, input } from '@angular/core';

/**
 * Slides a page's sidebar open and closed. Wrap the sidebar in it; the sidebar keeps its own width (stored or dragged)
 * and moves out to the left as a whole, clipped, while the wrapper's single grid column animates between 0 and that
 * width. Dragging the sidebar wider or narrower never animates: the column stays `1fr` and simply follows it.
 *
 * Closed, the sidebar stays mounted but is inert and, once the slide ends, invisible, so neither the focus nor a
 * screen reader reaches it.
 */
@Component({
    selector: 'app-sidebar-slide',
    template: `
        <div class="sidebar-slide__content">
            <ng-content />
        </div>
    `,
    styleUrl: './sidebar-slide.component.scss',
    host: {
        '[class.sidebar-slide--closed]': '!open()',
        '[attr.inert]': 'open() ? null : ""',
    },
})
export class SidebarSlideComponent {
    readonly open = input.required<boolean>();
}
