import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService } from '@shared/components';
import { CodeDefaults, GetMeResponse } from '@shared/models';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';
import { of } from 'rxjs';

import { ProfileService } from '../../../../../../../services/auth/profile.service';
import {
    API_URL,
    memberOf,
    ORGANIZATION_A,
    PROFILE_URL,
} from '../../../../../../../services/auth/testing/current-user-fixtures';
import { PREFERENCES_SAVE_DEBOUNCE_MS } from '../../../../../../../services/auth/user-preferences.service';
import { ConfigService } from '../../../../../../../services/config';
import { RuffDiagnosticsService } from '../../../../../../../shared/ruff-linter/services/ruff-diagnostics.service';
import { RuffWasmService } from '../../../../../../../shared/ruff-linter/services/ruff-wasm.service';
import { CodeEditorComponent } from '../../../../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { CodeSectionComponent } from './code-section.component';

const CODE_URL = '/api/profile/preferences/code/';
const APP_DEFAULT_TEMPLATE = 'def main():\n    return\n';
const TEMPLATE = 'Python node template';
const REQUEST_TIMEOUT = 'MCP request timeout (seconds)';
const CONNECTION_TIMEOUT = 'MCP connection timeout (seconds)';
const FONT_SIZE = 'Font size';

const NO_CODE_DEFAULTS: CodeDefaults = {
    python_template: null,
    mcp_timeout: null,
    mcp_init_timeout: null,
    editor_font_size: null,
    editor_word_wrap: true,
};

// jsdom has no ResizeObserver; the header button's collapse-on-overflow only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('CodeSectionComponent', () => {
    let fixture: ComponentFixture<CodeSectionComponent>;
    let http: HttpTestingController;
    /** What the user answers "Reset to defaults?" with. */
    let confirmsReset: boolean;

    beforeEach(() => {
        confirmsReset = true;
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(confirmsReset) } },
                // The linter runs as WebAssembly, which jsdom cannot load.
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
            ],
        });
        // Monaco does not run in jsdom: render its host element as an unknown custom element instead.
        TestBed.overrideComponent(CodeEditorComponent, {
            remove: { imports: [MonacoEditorModule, FormsModule] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
        localStorage.clear();
    });

    function render(code: Partial<CodeDefaults> = {}): void {
        const user: GetMeResponse = memberOf(ORGANIZATION_A);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...user,
            preferences: { ...user.preferences, code: { ...NO_CODE_DEFAULTS, ...code } },
        });
        fixture = TestBed.createComponent(CodeSectionComponent);
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function templateEditor(): CodeEditorComponent {
        return fixture.debugElement.query(By.directive(CodeEditorComponent)).componentInstance as CodeEditorComponent;
    }

    /** The code the template editor shows. */
    function shownTemplate(): string {
        return templateEditor().pythonCode;
    }

    /** What the editor reports as the user types (Monaco itself does not run here). */
    function editTemplate(text: string): void {
        fixture.debugElement.query(By.directive(CodeEditorComponent)).triggerEventHandler('pythonCodeChange', text);
        fixture.detectChanges();
    }

    function templateGroup(): HTMLElement {
        return element().querySelector<HTMLElement>(`[role="group"][aria-labelledby]`)!;
    }

    /** What a screen reader reads after an element's name: the texts its `aria-describedby` points at. */
    function descriptions(described: Element): string[] {
        const ids = described.getAttribute('aria-describedby')?.split(' ') ?? [];
        return ids.map((id) => element().querySelector(`[id="${id}"]`)?.textContent?.trim() ?? '');
    }

    function numberInput(label: string): HTMLInputElement {
        return element().querySelector<HTMLInputElement>(`app-settings-number-input input[aria-label="${label}"]`)!;
    }

    function shownNumber(label: string): string {
        return numberInput(label).value.replace(/[\s,]/g, '');
    }

    function typeNumber(label: string, text: string): void {
        const input = numberInput(label);
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** The row labelled `label`. */
    function row(label: string): HTMLElement {
        return Array.from(element().querySelectorAll<HTMLElement>('app-settings-row')).find(
            (candidate) => candidate.querySelector('.settings-row__label')?.textContent?.trim() === label
        )!;
    }

    function toggle(label: string): HTMLInputElement {
        return row(label).querySelector<HTMLInputElement>('app-toggle-switch input')!;
    }

    /** The field's reset button: always there, so the row keeps its width, but disabled while the default applies. */
    function resetButton(label: string): HTMLButtonElement {
        return element().querySelector<HTMLButtonElement>(`button[aria-label="Reset ${label} to default"]`)!;
    }

    function isEnabled(button: HTMLButtonElement): boolean {
        return !button.disabled;
    }

    /** The header's "Reset to defaults": always there, so the header keeps its height, but hidden at times. */
    function headerReset(): HTMLButtonElement {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('button')).find((button) =>
            button.textContent?.includes('Reset to defaults')
        )!;
    }

    function isShown(button: HTMLElement): boolean {
        return getComputedStyle(button).visibility !== 'hidden';
    }

    function savedBody(): unknown {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        const save = http.expectOne({ method: 'PATCH', url: CODE_URL });
        save.flush({ ...NO_CODE_DEFAULTS, ...(save.request.body as Partial<CodeDefaults>) });
        fixture.detectChanges();
        return save.request.body;
    }

    function expectNoSave(): void {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        http.expectNone({ method: 'PATCH', url: CODE_URL });
    }

    it('shows the app defaults while nothing is stored, with nothing to reset', () => {
        render();

        expect(shownTemplate()).toBe(APP_DEFAULT_TEMPLATE);
        expect(shownNumber(REQUEST_TIMEOUT)).toBe('30');
        expect(shownNumber(CONNECTION_TIMEOUT)).toBe('10');
        for (const label of [TEMPLATE, REQUEST_TIMEOUT, CONNECTION_TIMEOUT]) {
            expect(isEnabled(resetButton(label))).toBe(false);
        }
        expect(isShown(headerReset())).toBe(false);
        expect(descriptions(templateGroup())).toContain('Default');
        expect(numberInput(FONT_SIZE).value).toBe('');
        expect(numberInput(FONT_SIZE).placeholder).toBe('Editor default');
        expect(row(FONT_SIZE).querySelector('.settings-row__hint')!.textContent!.trim()).toBe(
            'The size of the text in code editors, in pixels. Empty: 14, or 12 on a Mac'
        );
        expect(isEnabled(resetButton(FONT_SIZE))).toBe(false);
        expect(toggle('Word wrap').checked).toBe(true);
    });

    it.each([
        {
            case: 'a template of my own',
            stored: null,
            text: 'def main():\n    return 1\n',
            saved: 'def main():\n    return 1\n',
        },
        { case: 'the app default template', stored: 'def main(): pass', text: APP_DEFAULT_TEMPLATE, saved: null },
        { case: 'a blank template', stored: 'def main(): pass', text: '  \n', saved: null },
    ])('editing in $case saves $saved', ({ stored, text, saved }) => {
        render({ python_template: stored });

        editTemplate(text);

        expect(savedBody()).toEqual({ python_template: saved });
    });

    it('keeps a blank template on screen while the user is still editing it', () => {
        render({ python_template: 'def main(): pass' });

        editTemplate('');
        savedBody();

        expect(shownTemplate()).toBe('');
    });

    it('a template of 20000 characters is saved', () => {
        render();

        editTemplate('a'.repeat(20000));

        expect(templateGroup().getAttribute('aria-invalid')).toBe('false');
        expect(savedBody()).toEqual({ python_template: 'a'.repeat(20000) });
    });

    it('a template of 20001 characters is marked and not saved', () => {
        render();

        editTemplate('a'.repeat(20001));

        expectNoSave();
        expect(templateGroup().getAttribute('aria-invalid')).toBe('true');
        expect(descriptions(templateGroup())).toContain('Enter at most 20000 characters');
    });

    it('shows the stored template again when the server rejects the edit', () => {
        render({ python_template: 'def main(): pass' });

        editTemplate('def main(): return 2');
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        http.expectOne({ method: 'PATCH', url: CODE_URL }).flush(
            { python_template: ['Enter at most 20000 characters.'] },
            { status: 400, statusText: 'Bad Request' }
        );
        fixture.detectChanges();

        expect(shownTemplate()).toBe('def main(): pass');
    });

    it('the template reset brings back the app default', () => {
        render({ python_template: 'def main(): pass' });
        expect(shownTemplate()).toBe('def main(): pass');
        expect(isEnabled(resetButton(TEMPLATE))).toBe(true);

        resetButton(TEMPLATE).click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ python_template: null });
        expect(shownTemplate()).toBe(APP_DEFAULT_TEMPLATE);
        expect(isEnabled(resetButton(TEMPLATE))).toBe(false);
    });

    describe('the template editor', () => {
        /** The key this browser keeps the editor's expanded state under. */
        const EXPANDED_KEY = 'settings-code-template-expanded';

        /** The header's Expand or Collapse button: the page draws it, with Copy and Reset, as the same button. */
        function expandButton(): HTMLButtonElement {
            return element().querySelector<HTMLButtonElement>(
                'app-code-editor button[aria-label="Expand editor"], app-code-editor button[aria-label="Collapse editor"]'
            )!;
        }

        function clickExpand(): void {
            expandButton().click();
            fixture.detectChanges();
        }

        function isExpanded(): boolean {
            return element()
                .querySelector('.code-section__layout')!
                .classList.contains('code-section__layout--expanded');
        }

        it('offers Copy, Expand and Reset in the editor header, in that order', () => {
            render();

            const names = Array.from(element().querySelectorAll('app-code-editor .right-section button')).map(
                (button) => button.getAttribute('aria-label')
            );
            expect(names).toEqual(['Copy code', 'Expand editor', `Reset ${TEMPLATE} to default`]);
        });

        it('is titled as the template, not as a tool entrypoint', () => {
            render();

            const group = element().querySelector('.python-template__field')!;
            const label = document.getElementById(group.getAttribute('aria-labelledby')!)!;
            expect(label.closest('app-code-editor .editor-title')).not.toBeNull();
            expect(label.textContent!.trim()).toBe(TEMPLATE);
            expect(descriptions(group)).toContain('Your template needs a main function — new Python nodes call it.');
        });

        it('expands to the full height beside the settings, collapses back, and remembers each in the browser', () => {
            render();
            expect(isExpanded()).toBe(false);
            expect(expandButton().getAttribute('aria-label')).toBe('Expand editor');

            clickExpand();

            expect(isExpanded()).toBe(true);
            expect(expandButton().getAttribute('aria-label')).toBe('Collapse editor');
            expect(element().querySelector('app-column-resize-divider')).not.toBeNull();
            expect(templateEditor().editorHeight()).toBeNull();
            expect(localStorage.getItem(EXPANDED_KEY)).toBe('true');

            clickExpand();

            expect(isExpanded()).toBe(false);
            expect(templateEditor().editorHeight()).toBe(240);
            expect(element().querySelector('app-column-resize-divider')).toBeNull();
            expect(localStorage.getItem(EXPANDED_KEY)).toBe('false');
        });

        it.each([
            { kept: 'true', expanded: true },
            { kept: 'false', expanded: false },
            { kept: null, expanded: false },
        ])('opens expanded: $expanded, when the browser kept $kept', ({ kept, expanded }) => {
            if (kept !== null) localStorage.setItem(EXPANDED_KEY, kept);

            render();

            expect(isExpanded()).toBe(expanded);
        });

        it('still opens, collapsed, when the browser storage cannot be read', () => {
            const getItem = Storage.prototype.getItem;
            vi.spyOn(Storage.prototype, 'getItem').mockImplementation(function (this: Storage, key: string) {
                if (key === EXPANDED_KEY) throw new Error('storage disabled');
                return getItem.call(this, key);
            });

            render();

            expect(isExpanded()).toBe(false);
        });
    });

    it.each([
        { label: REQUEST_TIMEOUT, text: '1', saved: { mcp_timeout: 1 } },
        { label: REQUEST_TIMEOUT, text: '1800', saved: { mcp_timeout: 1800 } },
        { label: CONNECTION_TIMEOUT, text: '1', saved: { mcp_init_timeout: 1 } },
        { label: CONNECTION_TIMEOUT, text: '120', saved: { mcp_init_timeout: 120 } },
        { label: FONT_SIZE, text: '12', saved: { editor_font_size: 12 } },
        { label: FONT_SIZE, text: '18', saved: { editor_font_size: 18 } },
    ])('$label $text is saved', ({ label, text, saved }) => {
        render();

        typeNumber(label, text);

        expect(numberInput(label).getAttribute('aria-invalid')).toBe('false');
        expect(savedBody()).toEqual(saved);
    });

    it.each([
        { label: REQUEST_TIMEOUT, text: '0', error: 'Enter a value from 1 to 1800' },
        { label: REQUEST_TIMEOUT, text: '1801', error: 'Enter a value from 1 to 1800' },
        { label: CONNECTION_TIMEOUT, text: '0', error: 'Enter a value from 1 to 120' },
        { label: CONNECTION_TIMEOUT, text: '121', error: 'Enter a value from 1 to 120' },
        { label: FONT_SIZE, text: '11', error: 'Enter a value from 12 to 18' },
        { label: FONT_SIZE, text: '19', error: 'Enter a value from 12 to 18' },
    ])('$label $text is marked and not saved', ({ label, text, error }) => {
        render();

        typeNumber(label, text);

        expectNoSave();
        expect(descriptions(numberInput(label))).toContain(error);
    });

    it('the font size reset brings back the editor default', () => {
        render({ editor_font_size: 16 });

        resetButton(FONT_SIZE).click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ editor_font_size: null });
        expect(numberInput(FONT_SIZE).value).toBe('');
        expect(isEnabled(resetButton(FONT_SIZE))).toBe(false);
    });

    it('switching Word wrap saves it, and the code editors offer no minimap setting', () => {
        render();

        toggle('Word wrap').click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ editor_word_wrap: false });
        expect(element().textContent).not.toContain('Minimap');
        expect(isShown(headerReset())).toBe(true);
    });

    it('"Reset to defaults" clears every setting in one save', () => {
        render({
            python_template: 'def main(): pass',
            mcp_timeout: 120,
            mcp_init_timeout: 25,
            editor_font_size: 16,
            editor_word_wrap: false,
        });
        expect(isShown(headerReset())).toBe(true);

        headerReset().click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({
            python_template: null,
            mcp_timeout: null,
            mcp_init_timeout: null,
            editor_font_size: null,
            editor_word_wrap: true,
        });
        expect(shownTemplate()).toBe(APP_DEFAULT_TEMPLATE);
        expect(shownNumber(REQUEST_TIMEOUT)).toBe('30');
        expect(shownNumber(CONNECTION_TIMEOUT)).toBe('10');
        expect(numberInput(FONT_SIZE).value).toBe('');
        expect(toggle('Word wrap').checked).toBe(true);
        expect(isShown(headerReset())).toBe(false);
    });

    it('"Reset to defaults" changes nothing when the user cancels', () => {
        render({ python_template: 'def main(): pass' });
        confirmsReset = false;

        headerReset().click();
        fixture.detectChanges();

        expectNoSave();
        expect(shownTemplate()).toBe('def main(): pass');
    });
});
