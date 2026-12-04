import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ShortcutSettings } from '@shared/models';

import {
    activeOrgInterceptor,
    ORGANIZATION_HEADER,
} from '../../../../../../../core/interceptors/active-org.interceptor';
import { PLATFORM_IS_MAC } from '../../../../../../../core/services/platform-is-mac.token';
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

    /** Hidden, a button is out of sight, out of the tab order, and out of reach of a click or a screen reader. */
    function isShown(button: HTMLElement): boolean {
        return getComputedStyle(button).visibility !== 'hidden';
    }

    /** The editor dialog, rendered in an overlay outside the section. */
    function editorDialog(): HTMLElement | null {
        return document.querySelector('app-shortcut-editor-dialog');
    }

    function buttonIn(container: Element, name: string): HTMLButtonElement {
        return Array.from(container.querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => (button.getAttribute('aria-label') ?? button.textContent ?? '').trim() === name
        )!;
    }

    /** The row labelled `label`. */
    function row(label: string): HTMLElement {
        return Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('app-settings-row')
        ).find((candidate) => candidate.querySelector('.settings-row__label')?.textContent?.trim() === label)!;
    }

    function sendKeyOption(label: string): HTMLButtonElement {
        return Array.from(row(SEND_WITH).querySelectorAll<HTMLButtonElement>('.segmented__option')).find(
            (option) => option.textContent?.trim() === label
        )!;
    }

    function sendKeyHint(): string {
        return row(SEND_WITH).querySelector('.settings-row__hint')!.textContent!.trim();
    }

    /** The section's header and the editor's own list settle first; the preference saves wait out their debounce. */
    async function settleWithFakeSaveTimers(): Promise<void> {
        await answerFlows(expectFlowsRequest(), []);
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    }

    it('shows Enter as the chat send key by default, with the hint for both choices', async () => {
        await settleWithFakeSaveTimers();

        expect(sendKeyOption('Enter').getAttribute('aria-pressed')).toBe('true');
        expect(sendKeyOption('Ctrl+Enter').getAttribute('aria-pressed')).toBe('false');
        expect(sendKeyHint()).toBe(
            'Ctrl+Enter sends with either choice. A new line: Shift+Enter if Enter sends, otherwise Enter'
        );
    });

    it('picking Ctrl+Enter saves it in the general section and keeps the hint as it was', async () => {
        await settleWithFakeSaveTimers();
        const hintBefore = sendKeyHint();

        sendKeyOption('Ctrl+Enter').click();
        render();
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);

        const save = http.expectOne({ method: 'PATCH', url: GENERAL_URL });
        expect(save.request.body).toEqual({ chat_send_key: 'ctrl_enter' });
        save.flush({ display_timezone: null, default_timezone: null, chat_send_key: 'ctrl_enter' });
        render();
        expect(sendKeyOption('Ctrl+Enter').getAttribute('aria-pressed')).toBe('true');
        expect(sendKeyHint()).toBe(hintBefore);
    });

    it('picking the send key already in effect saves nothing', async () => {
        await settleWithFakeSaveTimers();

        sendKeyOption('Enter').click();
        render();
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);

        http.expectNone({ method: 'PATCH', url: GENERAL_URL });
    });

    it('opens the new-shortcut editor in a dialog from the header, and gives the focus back on Cancel', async () => {
        await answerFlows(expectFlowsRequest(), []);
        expect(editorDialog()).toBeNull();

        headerButton('Add shortcut')!.click();
        render();

        const dialog = editorDialog()!;
        expect(dialog.querySelector('.shortcut-editor-dialog__title')!.textContent!.trim()).toBe('Add shortcut');
        // The list keeps its place: no editor opens inside it.
        expect(fixture.nativeElement.querySelector('app-shortcut-editor')).toBeNull();

        buttonIn(dialog, 'Cancel').click();
        render();

        expect(editorDialog()).toBeNull();
        expect(document.activeElement).toBe(headerButton('Add shortcut'));
    });

    it("edits an additional shortcut in a dialog, and gives the focus back to the row's Edit on close", async () => {
        await answerFlows(expectFlowsRequest(), [
            { id: 12, name: 'Billing' },
            { id: 34, name: 'Support' },
        ]);
        const edit = buttonIn(fixture.nativeElement, 'Edit Subgraph: Billing shortcut');

        edit.click();
        render();

        const dialog = editorDialog()!;
        expect(dialog.querySelector('.shortcut-editor-dialog__title')!.textContent!.trim()).toBe('Edit shortcut');
        expect(fixture.nativeElement.querySelector('app-shortcut-editor')).toBeNull();

        buttonIn(dialog, 'Close dialog').click();
        render();

        expect(editorDialog()).toBeNull();
        expect(document.activeElement).toBe(buttonIn(fixture.nativeElement, 'Edit Subgraph: Billing shortcut'));
    });

    it('offers the reset of every editable key, disabled while the key is the default', async () => {
        await answerFlows(expectFlowsRequest(), []);
        const resets = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('.shortcuts__reset-key button')
        );
        const changed = resets.filter((button) => !button.disabled).map((button) => button.getAttribute('aria-label'));

        expect(resets.length).toBeGreaterThan(1);
        // Only the Python node's key differs from its default.
        expect(changed).toEqual(['Reset Python Node key']);
    });

    it('resets every key to its default from the header, after the confirmation', async () => {
        await answerFlows(expectFlowsRequest(), []);
        expect(isShown(headerButton('Reset to defaults')!)).toBe(true);

        headerButton('Reset to defaults')!.click();
        render();
        const dialog = document.querySelector('app-confirmation-dialog')!;
        expect((dialog.querySelector('.dialog-message')!.textContent ?? '').trim()).toBe(
            'Every node and flow action gets its own key back.'
        );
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
        render();

        // Nothing differs from the defaults any more, so the header no longer offers the reset.
        expect(isShown(headerButton('Reset to defaults')!)).toBe(false);
        expect(isShown(headerButton('Add shortcut')!)).toBe(true);
    });

    it("shortcuts section loads the active org's flows for subgraph labels", async () => {
        const request = expectFlowsRequest();
        expect(request.request.headers.get(ORGANIZATION_HEADER)).toBe(String(ORGANIZATION_A.id));

        await answerFlows(request, [
            { id: 12, name: 'Billing' },
            { id: 34, name: 'Support' },
        ]);

        // No flow is open here, so none of them is named "this flow".
        expect(additionalLabels()).toEqual(['Subgraph: Billing', 'Subgraph: Support']);
    });

    it('loads the flows again when the user switches organization', async () => {
        await answerFlows(expectFlowsRequest(), [
            { id: 12, name: 'Billing' },
            { id: 34, name: 'Support' },
        ]);

        TestBed.inject(ActiveOrgService).set(ORGANIZATION_B.id);
        await settle();
        const request = expectFlowsRequest();
        expect(request.request.headers.get(ORGANIZATION_HEADER)).toBe(String(ORGANIZATION_B.id));
        await answerFlows(request, [{ id: 34, name: 'Support in B' }]);

        expect(additionalLabels()).toEqual(['Subgraph: Flow not available', 'Subgraph: Support in B']);
    });

    it('still lists the shortcuts when the flows cannot be loaded', async () => {
        expectFlowsRequest().flush('Server error', { status: 500, statusText: 'Internal Server Error' });
        await settle();

        expect(additionalLabels()).toEqual(['Subgraph: Flow not available', 'Subgraph: Flow not available']);
    });
});

describe('ShortcutsSectionComponent on a Mac', () => {
    let fixture: ComponentFixture<ShortcutsSectionComponent>;
    let http: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(withInterceptors([activeOrgInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                { provide: PLATFORM_IS_MAC, useValue: true },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        TestBed.inject(ActiveOrgService).set(ORGANIZATION_A.id);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush(memberOf(ORGANIZATION_A));
        fixture = TestBed.createComponent(ShortcutsSectionComponent);
        fixture.detectChanges();
        TestBed.tick();
        http.expectOne((request) => request.method === 'GET' && request.url === GRAPH_LIGHT_URL).flush({
            count: 0,
            next: null,
            previous: null,
            results: [],
        });
    });

    afterEach(() => {
        http.verify();
        localStorage.clear();
        vi.unstubAllGlobals();
    });

    it('names Ctrl+Enter the Mac way, in the choice and in the hint', () => {
        const row = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('app-settings-row')).find(
            (candidate) => candidate.querySelector('.settings-row__label')?.textContent?.trim() === SEND_WITH
        )!;

        expect(Array.from(row.querySelectorAll('.segmented__option'), (option) => option.textContent?.trim())).toEqual([
            'Enter',
            '⌘Enter',
        ]);
        expect(row.querySelector('.settings-row__hint')!.textContent!.trim()).toBe(
            '⌘Enter sends with either choice. A new line: Shift+Enter if Enter sends, otherwise Enter'
        );
    });
});
