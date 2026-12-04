import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { WebhookTriggerModel } from '@shared/models';
import { WebhookTriggerService } from '@shared/services';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ConfigService } from '../../services/config';
import { WebhookTriggerStatesStorageService } from './webhook-trigger-states-storage.service';

const TRIGGERS_URL = '/api/webhook-triggers/';

function trigger(id: number, isEnabled = true): WebhookTriggerModel {
    return { id, path: `hook-${id}`, is_enabled: isEnabled };
}

let store: WebhookTriggerStatesStorageService;
let http: HttpTestingController;

function setUp(canReadWebhooks: boolean): void {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: PermissionsService, useValue: { can: () => canReadWebhooks } },
        ],
    });
    store = TestBed.inject(WebhookTriggerStatesStorageService);
    http = TestBed.inject(HttpTestingController);
}

/** A change the app made to a trigger anywhere (a node panel's switch, Settings > Webhook Triggers). */
function triggerChangedElsewhere(): void {
    TestBed.inject(WebhookTriggerService).changed$.next();
}

afterEach(() => http.verify());

describe('WebhookTriggerStatesStorageService', () => {
    it("on logout or an org switch forgets the states and drops a list in flight, so the previous org's triggers never show", () => {
        setUp(true);
        store.attachCanvas();
        store.load();
        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1)] });
        expect(store.isOnline(1)).toBe(true);

        store.clear();
        expect(store.isOnline(1)).toBe(false);

        store.load();
        const previousOrgList = http.expectOne(TRIGGERS_URL);
        store.clear();

        expect(previousOrgList.cancelled).toBe(true);
        expect(store.isOnline(1)).toBe(false);
    });

    it('asks nothing of a user who may not read webhook triggers', () => {
        setUp(false);

        store.attachCanvas();
        store.load();

        http.expectNone(TRIGGERS_URL);
        expect(store.isOnline(1)).toBe(false);
    });

    it('shows a switch made elsewhere once the next flow with trigger nodes is opened, with one list', () => {
        setUp(true);
        store.attachCanvas();
        store.load();
        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1, true)] });
        // Each trigger node of a flow asks; the list stays as it is.
        store.load();
        http.expectNone(TRIGGERS_URL);

        // Switched off in another tab, then another flow is opened in the canvas and its trigger nodes ask.
        store.refreshOnNextLoad();
        store.load();
        store.load();
        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1, false)] });

        expect(store.isOnline(1)).toBe(false);
    });
});

describe('WebhookTriggerStatesStorageService while the list follows trigger changes', () => {
    beforeEach(() => {
        setUp(true);
        store.attachCanvas();
        store.load();
        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1, true)] });
    });

    it('keeps the states shown when a list fails, and lists again on the next change', () => {
        triggerChangedElsewhere();
        http.expectOne(TRIGGERS_URL).flush('boom', { status: 500, statusText: 'Server Error' });
        expect(store.isOnline(1)).toBe(true);

        triggerChangedElsewhere();
        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1, false)] });

        expect(store.isOnline(1)).toBe(false);
    });

    it('drops an older list answered after a newer one was asked for', () => {
        // Switched off, then on again, before the first list is answered.
        triggerChangedElsewhere();
        triggerChangedElsewhere();
        const [older, newer] = http.match(TRIGGERS_URL);
        newer.flush({ results: [trigger(1, true)] });

        expect(older.cancelled).toBe(true);
        expect(store.isOnline(1)).toBe(true);
    });
});

describe('WebhookTriggerStatesStorageService when the flow canvas is gone', () => {
    beforeEach(() => setUp(true));

    it('lists nothing on a trigger change after the last canvas is destroyed, and once for the next canvas', () => {
        const detach = store.attachCanvas();
        store.load();
        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1, true)] });

        detach();
        triggerChangedElsewhere();
        http.expectNone(TRIGGERS_URL);

        // Switched off meanwhile; the next flow's trigger nodes show it.
        store.attachCanvas();
        store.load();
        store.load();
        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1, false)] });
        expect(store.isOnline(1)).toBe(false);
    });

    it('keeps following changes while another canvas is still mounted', () => {
        const detachEditor = store.attachCanvas();
        store.attachCanvas();
        store.load();
        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1, true)] });

        detachEditor();
        detachEditor();
        triggerChangedElsewhere();

        http.expectOne(TRIGGERS_URL).flush({ results: [trigger(1, false)] });
        expect(store.isOnline(1)).toBe(false);
    });
});
