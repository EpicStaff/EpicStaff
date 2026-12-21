import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { GraphSessionStatusBadgeComponent } from '@shared/components';
import { GraphSessionStatus } from '@shared/models';

import { FlowSessionStatusFilterDropdownComponent } from './flow-session-status-filter-dropdown.component';

describe('FlowSessionStatusFilterDropdownComponent', () => {
    it('shows each status as the sessions table badge, in the table order, after a plain "All"', () => {
        TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
        const fixture = TestBed.createComponent(FlowSessionStatusFilterDropdownComponent);
        fixture.detectChanges();

        fixture.debugElement.query(By.css('[data-test="session-status-filter-toggle"]')).nativeElement.click();
        fixture.detectChanges();

        const options = fixture.debugElement.queryAll(By.css('.status-option')).map((option) => {
            const badge = option.query(By.directive(GraphSessionStatusBadgeComponent));
            if (!badge) return { text: (option.nativeElement as HTMLElement).textContent?.trim() };
            const instance = badge.componentInstance as GraphSessionStatusBadgeComponent;
            return { badge: instance.status(), short: instance.short() };
        });
        expect(options).toEqual([
            { text: 'All' },
            { badge: GraphSessionStatus.RUNNING, short: true },
            { badge: GraphSessionStatus.ERROR, short: true },
            { badge: GraphSessionStatus.ENDED, short: true },
            { badge: GraphSessionStatus.WAITING_FOR_USER, short: true },
            { badge: GraphSessionStatus.PENDING, short: true },
            { badge: GraphSessionStatus.EXPIRED, short: true },
            { badge: GraphSessionStatus.STOP, short: true },
        ]);
    });
});
