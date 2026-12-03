import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { EmbeddingConfig, GetMeResponse, KnowledgeDefaults } from '@shared/models';
import { of } from 'rxjs';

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
import { KnowledgeSectionComponent } from './knowledge-section.component';

const KNOWLEDGE_URL = '/api/profile/preferences/knowledge/';
const EMBEDDING_CONFIGS_URL = '/api/embedding-configs/';

const NO_KNOWLEDGE_DEFAULTS: KnowledgeDefaults = {
    chunk_strategy: null,
    chunk_size: null,
    chunk_overlap: null,
    search_limit: null,
    similarity_threshold: null,
    embedder_id: {},
};

function embeddingConfig(id: number, customName: string): EmbeddingConfig {
    return { id, custom_name: customName, model: 1 } as EmbeddingConfig;
}

// jsdom has no ResizeObserver; the embedder picker's overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('KnowledgeSectionComponent', () => {
    let fixture: ComponentFixture<KnowledgeSectionComponent>;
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
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
        vi.unstubAllGlobals();
        localStorage.clear();
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => element.remove());
    });

    /** The section in org A, which has the embedders "Small" (5) and "Large" (6). */
    function render(knowledge: Partial<KnowledgeDefaults> = {}): void {
        const user: GetMeResponse = memberOf(ORGANIZATION_A, ORGANIZATION_B);
        TestBed.inject(ActiveOrgService).set(ORGANIZATION_A.id);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...user,
            preferences: { ...user.preferences, knowledge: { ...NO_KNOWLEDGE_DEFAULTS, ...knowledge } },
        });
        fixture = TestBed.createComponent(KnowledgeSectionComponent);
        fixture.detectChanges();
        http.expectOne((request) => request.url.startsWith(EMBEDDING_CONFIGS_URL)).flush({
            count: 2,
            next: null,
            previous: null,
            results: [embeddingConfig(5, 'Small'), embeddingConfig(6, 'Large')],
        });
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function embedderTrigger(): HTMLButtonElement {
        return element().querySelector<HTMLButtonElement>('app-select .selector__btn')!;
    }

    function pickEmbedder(name: string): void {
        embedderTrigger().click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option'))
            .find((option) => option.textContent?.trim() === name)!
            .click();
        fixture.detectChanges();
    }

    /** "Clear" under the open list: the picker offers no empty option of its own. */
    function clearEmbedder(): void {
        embedderTrigger().click();
        fixture.detectChanges();
        document.querySelector<HTMLButtonElement>('.selector__footer button')!.click();
        fixture.detectChanges();
    }

    function strategy(label: string): HTMLButtonElement {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('.segmented__option')).find(
            (option) => option.textContent?.trim() === label
        )!;
    }

    function numberField(label: string): HTMLElement {
        return element()
            .querySelector(`app-settings-number-input input[aria-label="${label}"]`)!
            .closest('app-settings-number-input')!;
    }

    function numberInput(label: string): HTMLInputElement {
        return numberField(label).querySelector('input')!;
    }

    /** The field's text without the thousands separators the locale groups it with. */
    function shown(label: string): string {
        return numberInput(label).value.replace(/[\s,]/g, '');
    }

    function fieldError(label: string): string | undefined {
        return numberField(label).querySelector('.input__message')?.textContent?.trim();
    }

    /** The field's reset button: always there, so the row keeps its width, but disabled while the default applies. */
    function resetButton(label: string): HTMLButtonElement {
        return numberField(label).querySelector<HTMLButtonElement>(`button[aria-label="Reset ${label} to default"]`)!;
    }

    function isEnabled(button: HTMLButtonElement): boolean {
        return !button.disabled;
    }

    /** The header's "Reset to defaults": always there, so the header keeps its height, but hidden at times. */
    function headerReset(): HTMLButtonElement {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('.settings-section__actions button')).find(
            (button) => button.textContent?.includes('Reset to defaults')
        )!;
    }

    /** Hidden, a button is out of sight, out of the tab order, and out of reach of a click or a screen reader. */
    function isShown(button: HTMLElement): boolean {
        return getComputedStyle(button).visibility !== 'hidden';
    }

    function type(label: string, text: string): void {
        const input = numberInput(label);
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function savedBody(): unknown {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        const save = http.expectOne({ method: 'PATCH', url: KNOWLEDGE_URL });
        save.flush({ ...NO_KNOWLEDGE_DEFAULTS, ...(save.request.body as Partial<KnowledgeDefaults>) });
        fixture.detectChanges();
        return save.request.body;
    }

    function expectNoSave(): void {
        vi.advanceTimersByTime(PREFERENCES_SAVE_DEBOUNCE_MS);
        http.expectNone({ method: 'PATCH', url: KNOWLEDGE_URL });
    }

    it("saves the picked embedder under the active org's id", () => {
        render();

        expect(embedderTrigger().textContent?.trim()).toBe('None');
        expect(isShown(headerReset())).toBe(false);

        pickEmbedder('Large');

        expect(savedBody()).toEqual({ embedder_id: { [ORGANIZATION_A.id]: 6 } });
        expect(embedderTrigger().textContent?.trim()).toBe('Large');
        expect(isShown(headerReset())).toBe(true);
    });

    it("Clear clears only the active org's embedder", () => {
        render({ embedder_id: { [ORGANIZATION_A.id]: 5, [ORGANIZATION_B.id]: 9 } });

        expect(embedderTrigger().textContent?.trim()).toBe('Small');

        clearEmbedder();

        expect(savedBody()).toEqual({ embedder_id: { [ORGANIZATION_A.id]: null } });
        expect(embedderTrigger().textContent?.trim()).toBe('None');
    });

    it('offers the embedders only, with no "None" among them', () => {
        render();

        embedderTrigger().click();
        fixture.detectChanges();

        expect(
            Array.from(document.querySelectorAll('.selector__option'), (option) => option.textContent?.trim())
        ).not.toContain('None');
        expect(document.querySelector('.selector__footer button')!.textContent!.trim()).toBe('Clear');
    });

    it.each([
        { case: 'one the org no longer has', embedderId: { [ORGANIZATION_A.id]: 99 } },
        { case: "another org's only", embedderId: { [ORGANIZATION_B.id]: 5 } },
    ])('an embedder that is $case shows as None and offers no "Reset to defaults"', ({ embedderId }) => {
        render({ embedder_id: embedderId });

        expect(embedderTrigger().textContent?.trim()).toBe('None');
        expect(isShown(headerReset())).toBe(false);
    });

    it.each([
        { stored: null, picked: 'Character', saved: 'character' },
        { stored: 'character', picked: 'Token', saved: null },
    ] as const)('picking $picked over $stored saves $saved', ({ stored, picked, saved }) => {
        render({ chunk_strategy: stored });

        strategy(picked).click();
        fixture.detectChanges();

        expect(savedBody()).toEqual({ chunk_strategy: saved });
        expect(strategy(picked).getAttribute('aria-pressed')).toBe('true');
    });

    it.each([
        { label: 'Chunk size', key: 'chunk_size', stored: 500, displayed: '500', appDefault: '1000' },
        { label: 'Chunk overlap', key: 'chunk_overlap', stored: 50, displayed: '50', appDefault: '150' },
        { label: 'Search limit', key: 'search_limit', stored: 10, displayed: '10', appDefault: '3' },
        {
            label: 'Similarity threshold',
            key: 'similarity_threshold',
            stored: 0.35,
            displayed: '0.35',
            appDefault: '0.2',
        },
    ] as const)(
        '$label shows $displayed, and its reset button brings back the app default',
        ({ label, key, stored, displayed, appDefault }) => {
            render({ [key]: stored });

            expect(shown(label)).toBe(displayed);

            resetButton(label).click();

            expect(savedBody()).toEqual({ [key]: null });
            expect(shown(label)).toBe(appDefault);
            expect(isEnabled(resetButton(label))).toBe(false);
        }
    );

    it('saves a typed similarity threshold as the 0 to 1 value the knowledge search shows', () => {
        render();

        type('Similarity threshold', '0.45');

        expect(savedBody()).toEqual({ similarity_threshold: 0.45 });
    });

    it.each([
        { stored: {}, label: 'Chunk overlap', text: '500', saved: { chunk_overlap: 500 } },
        { stored: { chunk_size: 500 }, label: 'Chunk overlap', text: '250', saved: { chunk_overlap: 250 } },
        { stored: {}, label: 'Chunk size', text: '300', saved: { chunk_size: 300 } },
    ])('saves $label $text with $stored: the overlap is exactly half of the size', ({ stored, label, text, saved }) => {
        render(stored);

        type(label, text);

        expect(savedBody()).toEqual(saved);
        expect(fieldError(label)).toBeUndefined();
    });

    it.each([
        {
            stored: {},
            label: 'Chunk overlap',
            text: '501',
            error: 'Enter a value from 0 to 500, at most half of the chunk size',
        },
        {
            stored: { chunk_size: 500 },
            label: 'Chunk overlap',
            text: '251',
            error: 'Enter a value from 0 to 250, at most half of the chunk size',
        },
        {
            stored: {},
            label: 'Chunk size',
            text: '299',
            error: 'Enter a value from 300 to 8000, at least twice the chunk overlap',
        },
    ])('$label $text with $stored is marked and not saved', ({ stored, label, text, error }) => {
        render(stored);

        type(label, text);

        expectNoSave();
        expect(numberInput(label).getAttribute('aria-invalid')).toBe('true');
        expect(fieldError(label)).toBe(error);
    });

    it('saves a held chunk size once a smaller overlap makes room for it', () => {
        render();

        type('Chunk size', '100');
        expectNoSave();

        type('Chunk overlap', '50');

        expect(savedBody()).toEqual({ chunk_overlap: 50, chunk_size: 100 });
        expect(fieldError('Chunk size')).toBeUndefined();
    });

    it('does not reset the chunk size to a default less than twice the stored overlap', () => {
        render({ chunk_size: 2000, chunk_overlap: 1000 });

        resetButton('Chunk size').click();
        fixture.detectChanges();

        expectNoSave();
        expect(fieldError('Chunk size')).toBe('Enter a value from 2000 to 8000, at least twice the chunk overlap');
        expect(isEnabled(resetButton('Chunk size'))).toBe(true);
    });

    it('"Reset to defaults" clears every setting and only the active org\'s embedder, in one save', () => {
        render({
            embedder_id: { [ORGANIZATION_A.id]: 5, [ORGANIZATION_B.id]: 9 },
            chunk_strategy: 'character',
            chunk_size: 500,
            search_limit: 10,
        });

        headerReset().focus();
        headerReset().click();
        fixture.detectChanges();

        expect(document.activeElement).toBe(embedderTrigger());
        expect(savedBody()).toEqual({
            chunk_strategy: null,
            chunk_size: null,
            chunk_overlap: null,
            search_limit: null,
            similarity_threshold: null,
            embedder_id: { [ORGANIZATION_A.id]: null },
        });
        expect(embedderTrigger().textContent?.trim()).toBe('None');
        expect(strategy('Token').getAttribute('aria-pressed')).toBe('true');
        expect(shown('Chunk size')).toBe('1000');
        expect(isShown(headerReset())).toBe(false);
    });

    it('"Reset to defaults" changes nothing when the user cancels', () => {
        render({ search_limit: 10 });
        confirmsReset = false;

        headerReset().click();

        expectNoSave();
        expect(shown('Search limit')).toBe('10');
    });
});
