import { DOCUMENT } from '@angular/common';
import { TestBed } from '@angular/core/testing';
import { ResourceCode } from '@shared/models';

import { SectionHeaderComponent } from './section-header.component';

/**
 * Renders a real section header into the document with its "+" marked as the tour anchor `addTourAnchor`, and laid
 * out (jsdom has none) so a tour step can target it. The "+" handler stops its click from bubbling to the document.
 * Its label tooltip needs a ResizeObserver: stub one in the spec.
 */
export function renderSectionHeaderForTour(
    resource: ResourceCode,
    addTourAnchor: string
): { addButton: HTMLButtonElement; destroy: () => void } {
    const fixture = TestBed.createComponent(SectionHeaderComponent);
    fixture.componentRef.setInput('label', 'Section');
    fixture.componentRef.setInput('expanded', true);
    fixture.componentRef.setInput('resource', resource);
    fixture.componentRef.setInput('addTourAnchor', addTourAnchor);
    fixture.detectChanges();
    TestBed.inject(DOCUMENT).body.appendChild(fixture.nativeElement);
    const addButton = (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
        'button[aria-label="Add"]'
    )!;
    Object.assign(addButton, {
        getBoundingClientRect: () => ({ x: 0, y: 0, top: 0, left: 0, width: 40, height: 40, right: 40, bottom: 40 }),
        checkVisibility: () => true,
    });
    return { addButton, destroy: () => fixture.destroy() };
}
