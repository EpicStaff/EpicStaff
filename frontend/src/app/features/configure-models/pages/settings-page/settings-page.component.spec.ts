import { provideHttpClient } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ActivePermissions, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { SettingsPageComponent } from './settings-page.component';

type Grants = Partial<Record<ResourceCode, ActionCode[]>>;

describe('SettingsPageComponent tabs', () => {
    let fixture: ComponentFixture<SettingsPageComponent>;

    function render(grants: Grants, isPluginsEnabled: boolean, isRealtimeEnabled = true): void {
        TestBed.configureTestingModule({
            imports: [SettingsPageComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                { provide: ConfigService, useValue: { isPluginsEnabled, isRealtimeEnabled } },
            ],
        });
        TestBed.inject(PermissionsService).setActivePermissions({
            org_id: 1,
            is_superadmin: false,
            role: { id: 1, name: 'Custom' },
            permissions: grants as ActivePermissions['permissions'],
        });
        fixture = TestBed.createComponent(SettingsPageComponent);
        fixture.detectChanges();
    }

    /** The tabs are links: their names, in page order. */
    function tabLabels(): string[] {
        return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('a[href]')).map(
            (tab) => tab.textContent?.trim() ?? ''
        );
    }

    it.each([
        ['Read on Audit, plugins on', { [ResourceCode.Audit]: [ActionCode.Read] }, true, ['Plugin activity']],
        ['Read on Audit, plugins off', { [ResourceCode.Audit]: [ActionCode.Read] }, false, []],
        ['no Read on Audit, plugins on', { [ResourceCode.LlmConfigs]: [ActionCode.Read] }, true, ['AI Models']],
    ])('gates Plugin activity on %s', (_case, grants, isPluginsEnabled, expected) => {
        render(grants, isPluginsEnabled);

        expect(tabLabels()).toEqual(expected);
    });

    it.each([
        ['on', true, ['Voice / Twilio']],
        ['off', false, []],
    ])(
        'shows Voice / Twilio to a role that may read voice only while voice is %s',
        (_case, isRealtimeEnabled, expected) => {
            render({ [ResourceCode.Voice]: [ActionCode.Read] }, false, isRealtimeEnabled);

            expect(tabLabels()).toEqual(expected);
        }
    );
});
