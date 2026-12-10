import { DialogRef } from '@angular/cdk/dialog';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { FLOW_EDITOR_PREVIEW } from '../../core/providers/flow-editor-preview.token';
import { FlowSettingsPanelComponent } from './flow-settings-panel.component';

function render(canUpdateFlows: boolean): ComponentFixture<FlowSettingsPanelComponent> {
    TestBed.configureTestingModule({
        providers: [
            { provide: DialogRef, useValue: { close: vi.fn() } },
            { provide: FLOW_EDITOR_PREVIEW, useValue: false },
            { provide: PermissionsService, useValue: { can: () => canUpdateFlows } },
        ],
    });
    const fixture = TestBed.createComponent(FlowSettingsPanelComponent);
    fixture.detectChanges();
    return fixture;
}

describe('FlowSettingsPanelComponent', () => {
    beforeEach(() => localStorage.clear());

    it.each([
        { case: 'a read-only user', canUpdateFlows: false, opens: false },
        { case: 'a user who may edit', canUpdateFlows: true, opens: true },
    ])('lets $case change the timezone: $opens', ({ canUpdateFlows, opens }) => {
        const fixture = render(canUpdateFlows);
        const timezoneButton: HTMLButtonElement = fixture.nativeElement.querySelector('.tz-selector__btn');

        timezoneButton.click();
        fixture.detectChanges();

        expect(timezoneButton.getAttribute('aria-expanded')).toBe(String(opens));
    });
});
