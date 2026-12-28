import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { FlowSessionStatusFilterDropdownComponent } from './flow-session-status-filter-dropdown.component';

describe('FlowSessionStatusFilterDropdownComponent', () => {
    it('offers "All" first, then each status in the table order', () => {
        TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
        const fixture = TestBed.createComponent(FlowSessionStatusFilterDropdownComponent);
        fixture.detectChanges();

        fixture.debugElement.query(By.css('[data-test="session-status-filter-toggle"]')).nativeElement.click();
        fixture.detectChanges();

        const options = fixture.debugElement
            .queryAll(By.css('.status-option'))
            .map((option) => (option.nativeElement as HTMLElement).textContent?.trim());
        expect(options).toEqual(['All', 'Running', 'Error', 'Completed', 'Waiting', 'Pending', 'Expired', 'Stopped']);
    });
});
