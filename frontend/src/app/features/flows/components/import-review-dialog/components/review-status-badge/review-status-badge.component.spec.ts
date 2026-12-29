import { TestBed } from '@angular/core/testing';

import { ReviewStatusBadgeComponent } from './review-status-badge.component';

describe('ReviewStatusBadgeComponent', () => {
    it.each([true, false])(
        'when clickable (reviewed=%s), toggles the review once without the click reaching the row around it',
        (reviewed) => {
            const fixture = TestBed.createComponent(ReviewStatusBadgeComponent);
            fixture.componentRef.setInput('reviewed', reviewed);
            fixture.componentRef.setInput('clickable', true);
            fixture.detectChanges();
            const element = fixture.nativeElement as HTMLElement;
            let toggles = 0;
            fixture.componentInstance.toggled.subscribe(() => toggles++);
            let reachedRow = false;
            element.addEventListener('click', () => (reachedRow = true));

            element.querySelector('button')!.click();

            expect(toggles).toBe(1);
            expect(reachedRow).toBe(false);
        }
    );

    it('cannot be toggled when not clickable', () => {
        const fixture = TestBed.createComponent(ReviewStatusBadgeComponent);
        fixture.componentRef.setInput('reviewed', false);
        fixture.detectChanges();

        expect((fixture.nativeElement as HTMLElement).querySelector('button')).toBeNull();
    });
});
