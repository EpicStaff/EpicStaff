import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ShortcutSettings } from '@shared/models';

import {
    activeOrgInterceptor,
    ORGANIZATION_HEADER,
} from '../../../../../../../core/interceptors/active-org.interceptor';
import { ActiveOrgService } from '../../../../../../../services/auth/active-org.service';
import { ProfileService } from '../../../../../../../services/auth/profile.service';
import {
    API_URL,
    memberOf,
    ORGANIZATION_A,
    ORGANIZATION_B,
    PROFILE_URL,
} from '../../../../../../../services/auth/testing/current-user-fixtures';
import { PREFERENCES_SAVE_DEBOUNCE_MS } from '../../../../../../../services/auth/user-preferences.service';
import { ConfigService } from '../../../../../../../services/config';
import { ResizeObserverStub } from '../../../../../../../visual-programming/components/shortcuts-editor/testing/shortcuts-editor.fixture';
import { ShortcutsSectionComponent } from './shortcuts-section.component';

const GRAPH_LIGHT_URL = '/api/graph-light/';
const GENERAL_URL = '/api/profile/preferences/general/';
const SEND_WITH = 'Send message with';

const SAVED_SHORTCUTS: ShortcutSettings = {
    custom: [
        { action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 12 } },
        { action: 'node.subgraph', keys: 'Alt+Digit2', params: { flowId: 34 } },
    ],
    // A changed node key, so the user has something to reset to the defaults.
    overrides: { 'node.python': 'Alt+KeyQ' },
};

describe('ShortcutsSectionComponent', () => {
    let fixture: ComponentFixture<ShortcutsSectionComponent>;
    let http: HttpTestingController;

    beforeEach(() => {
        localStorage.clear();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(withInterceptors([activeOrgInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        TestBed.inject(ActiveOrgService).set(ORGANIZATION_A.id);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...memberOf(ORGANIZATION_A, ORGANIZATION_B),
            custom_shortcuts: SAVED_SHORTCUTS,
        });
        fixture = TestBed.createComponent(ShortcutsSectionComponent);
        render();
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
        localStorage.clear();
        vi.unstubAllGlobals();
    });

    function render(): void {
        fixture.detectChanges();
        TestBed.tick();
    }

    async function settle(): Promise<void> {
        await fixture.whenStable();
        render();
    }

    function expectFlowsRequest(): TestRequest {
        return http.expectOne((request) => request.method === 'GET' && request.url === GRAPH_LIGHT_URL);
    }

    /** The resource hands the answer over a microtask later, so the list settles once the fixture is stable. */
    async function answerFlows(request: TestRequest, flows: { id: number; name: string }[]): Promise<void> {
        request.flush({
            count: flows.length,
            next: null,
            previous: null,
            results: flows.map((flow) => ({ ...flow, uuid: `uuid-${flow.id}`, description: '' })),
        });
        await settle();
    }

    function additionalLabels(): string[] {
        return Array.from(
            fixture.nativeElement.querySelectorAll('.shortcuts__row--custom .shortcuts__label') as NodeListOf<Element>,
            (label) => (label.textContent ?? '').trim()
        );
    }

    function headerButton(name: string): HTMLButtonElement | undefined {
        const header: HTMLElement = fixture.nativeElement.querySelector('.settings-section__header');
        return Array.from(header.querySelectorAll('button')).find(
            (button) => (button.textContent ?? '').trim() === name
        );
    }

    function sendKeyOption(label: string): HTMLButtonElement {
        const row = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('app-settings-row')).find(
            (candidate) => candidate.querySelector('.settings-row__label')?.textContent?.trim() === SEND_WITH
        )!;
        return Array.from(row.querySelectorAll<HTMLButtonElement>('.segmented__option')).find(
            (option) => option.textContent?.trim() === label
        )!;
    }

    /** The section's own flow list settles first; the preference saves wait out their debounce. */
    async function settleWithFakeSaveTimers(): Promise<void> {
        await answerFlows(expectFlowsRequest(), []);
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    }

    it('picking Ctrl+Enter as the chat send key saves it in the general section', async () => {
        await settleWithFakeSaveTimers();

        sendKeyOption('Ctrl+Enter').click();
        render();
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);

        const save = http.expectOne({ method: 'PATCH', url: GENERAL_URL });
        expect(save.request.body).toEqual({ chat_send_key: 'ctrl_enter' });
        save.flush({ display_timezone: null, default_timezone: null, chat_send_key: 'ctrl_enter' });
    });

    it('picking the send key already in effect saves nothing', async () => {
        await settleWithFakeSaveTimers();

        sendKeyOption('Enter').click();
        render();
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);

        http.expectNone({ method: 'PATCH', url: GENERAL_URL });
    });

    it('resets every key to its default from the header, after the confirmation', async () => {
        await answerFlows(expectFlowsRequest(), []);

        headerButton('Reset to defaults')!.click();
        render();
        const dialog = document.querySelector('app-confirmation-dialog')!;
        Array.from(dialog.querySelectorAll('button'))
            .find((button) => (button.textContent ?? '').trim() === 'Reset')!
            .click();
        render();

        const patch = http.expectOne({ method: 'PATCH', url: PROFILE_URL });
        expect(patch.request.body).toEqual({
            custom_shortcuts: {
                custom: SAVED_SHORTCUTS.custom,
                overrides: {},
            },
        });
        patch.flush({
            ...memberOf(ORGANIZATION_A, ORGANIZATION_B),
            custom_shortcuts: patch.request.body.custom_shortcuts,
        });
    });

    it("names the Subgraph shortcuts after the active organization's flows, and again after a switch", async () => {
        const first = expectFlowsRequest();
        expect(first.request.headers.get(ORGANIZATION_HEADER)).toBe(String(ORGANIZATION_A.id));
        await answerFlows(first, [
            { id: 12, name: 'Billing' },
            { id: 34, name: 'Support' },
        ]);
        // No flow is open here, so none of them is named "this flow".
        expect(additionalLabels()).toEqual(['Subgraph: Billing', 'Subgraph: Support']);

        TestBed.inject(ActiveOrgService).set(ORGANIZATION_B.id);
        await settle();
        const second = expectFlowsRequest();
        expect(second.request.headers.get(ORGANIZATION_HEADER)).toBe(String(ORGANIZATION_B.id));
        await answerFlows(second, [{ id: 34, name: 'Support in B' }]);

        expect(additionalLabels()).toEqual(['Subgraph: Flow not available', 'Subgraph: Support in B']);
    });
});
