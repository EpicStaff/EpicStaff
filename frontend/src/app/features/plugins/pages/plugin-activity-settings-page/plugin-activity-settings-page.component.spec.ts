import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { SelectComponent } from '@shared/components';
import { Observable, of, Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ApiGetRequest } from '../../../../core/models/api-request.model';
import {
    OrganizationServiceAccount,
    PluginActivityEvent,
    PluginActivityQuery,
} from '../../models/plugin-activity.model';
import { PluginActivityApiService } from '../../services/plugin-activity-api.service';
import { buildOrganizationServiceAccount, buildPluginActivityEvent } from '../../testing/plugin-fixtures';
import { PluginActivitySettingsPageComponent } from './plugin-activity-settings-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function activityPage(events: PluginActivityEvent[]): ApiGetRequest<PluginActivityEvent> {
    return { count: events.length, next: null, previous: null, results: events };
}

describe('PluginActivitySettingsPageComponent', () => {
    let fixture: ComponentFixture<PluginActivitySettingsPageComponent>;
    let element: HTMLElement;
    let api: {
        listOrganizationServiceAccounts: Mock<() => Observable<OrganizationServiceAccount[]>>;
        listOrganizationActivity: Mock<(query: PluginActivityQuery) => Observable<ApiGetRequest<PluginActivityEvent>>>;
    };

    function refresh(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        api = {
            listOrganizationServiceAccounts: vi.fn(() =>
                of([
                    buildOrganizationServiceAccount(),
                    buildOrganizationServiceAccount({
                        plugin: { identifier: 'notes', name: 'Notes', icon_url: '/api/plugin-public/notes/icon/' },
                    }),
                ])
            ),
            listOrganizationActivity: vi.fn(() => of(activityPage([buildPluginActivityEvent()]))),
        };
        TestBed.configureTestingModule({
            imports: [PluginActivitySettingsPageComponent],
            providers: [{ provide: PluginActivityApiService, useValue: api }],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    it('asks for the activity of the plugin picked, dropping the old list while it loads, and of all plugins again', () => {
        fixture = TestBed.createComponent(PluginActivitySettingsPageComponent);
        element = fixture.nativeElement as HTMLElement;
        refresh();
        expect(api.listOrganizationActivity).toHaveBeenCalledWith({ page: 1, pageSize: 50, plugin: null });
        const filter = fixture.debugElement.query(By.directive(SelectComponent)).componentInstance as SelectComponent;

        api.listOrganizationActivity.mockReturnValueOnce(new Subject<ApiGetRequest<PluginActivityEvent>>());
        filter.changed.emit('weather');
        refresh();

        expect(api.listOrganizationActivity).toHaveBeenLastCalledWith({ page: 1, pageSize: 50, plugin: 'weather' });
        expect(element.querySelector('app-plugin-activity-list .table-body')).toBeNull();

        filter.changed.emit(null);
        refresh();

        expect(api.listOrganizationActivity).toHaveBeenLastCalledWith({ page: 1, pageSize: 50, plugin: null });
    });
});
