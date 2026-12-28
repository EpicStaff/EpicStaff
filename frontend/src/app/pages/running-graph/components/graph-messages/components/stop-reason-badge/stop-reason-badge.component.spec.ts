import { TestBed } from '@angular/core/testing';

import { StopReasonBadgeComponent } from './stop-reason-badge.component';

describe('StopReasonBadgeComponent', () => {
    function render(stopReason: string): Element {
        const fixture = TestBed.createComponent(StopReasonBadgeComponent);
        fixture.componentRef.setInput('stopReason', stopReason);
        fixture.detectChanges();
        return (fixture.nativeElement as HTMLElement).querySelector('.status-badge')!;
    }

    it.each([
        ['completed', 'Completed', 'success'],
        ['schema_satisfied', 'Output matches schema', 'accent'],
        ['max_iter_reached', 'Max iterations reached', 'warning'],
        ['timeout', 'Timed out', 'error'],
        ['llm_error', 'LLM error', 'error'],
        // A reason the app does not know yet shows as it came, as a warning.
        ['quota_exhausted', 'quota_exhausted', 'warning'],
    ])('shows %s as "%s" in the %s tone', (stopReason, label, tone) => {
        const badge = render(stopReason);

        expect(badge.querySelector('.status-badge__label')?.textContent?.trim()).toBe(label);
        expect(badge.classList).toContain(`status-badge--${tone}`);
    });
});
