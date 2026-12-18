import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { StatusBadgeComponent } from '@shared/components';

import { TriggerFilterDropdownComponent } from './trigger-filter-dropdown.component';

describe('TriggerFilterDropdownComponent', () => {
    it('shows each trigger as the badge the sessions table gives it', () => {
        const fixture = TestBed.createComponent(TriggerFilterDropdownComponent);
        fixture.detectChanges();

        fixture.debugElement.query(By.css('.dropdown-toggle')).nativeElement.click();
        fixture.detectChanges();

        const options = fixture.debugElement.queryAll(By.css('.group-item')).map((option) => {
            const badge = option.query(By.directive(StatusBadgeComponent))?.componentInstance as
                | StatusBadgeComponent
                | undefined;
            return badge ? [badge.label(), badge.tone(), badge.icon()] : null;
        });
        expect(options).toEqual([
            ['Manual Run', 'neutral', 'player-play'],
            ['Schedule', 'orange', 'calendar'],
            ['Webhook', 'success', 'world'],
            ['Telegram', 'info', 'telegram'],
            ['Another flow', 'accent', 'hierarchy-2'],
            ['Dispatched by a flow', 'accent', 'send'],
        ]);
    });
});
