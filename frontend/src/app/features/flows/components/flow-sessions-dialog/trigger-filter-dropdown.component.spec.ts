import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { TriggerFilterDropdownComponent } from './trigger-filter-dropdown.component';

describe('TriggerFilterDropdownComponent', () => {
    it('offers each trigger as a checkbox with its name', () => {
        const fixture = TestBed.createComponent(TriggerFilterDropdownComponent);
        fixture.detectChanges();

        fixture.debugElement.query(By.css('.dropdown-toggle')).nativeElement.click();
        fixture.detectChanges();

        const options = fixture.debugElement.queryAll(By.css('.group-item')).map((option) => {
            const element = option.nativeElement as HTMLElement;
            return [element.querySelector('app-checkbox') !== null, element.textContent?.trim()];
        });
        expect(options).toEqual([
            [true, 'Manual Run'],
            [true, 'Schedule'],
            [true, 'Webhook'],
            [true, 'Telegram'],
            [true, 'Another flow'],
            [true, 'Dispatched by a flow'],
        ]);
    });
});
