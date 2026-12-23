import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { DecisionConfig, DecisionQuestion } from '@shared/models';
import { DecisionConfigStorageService, FullLLMConfigService } from '@shared/services';
import { of } from 'rxjs';

import { PromptConfig } from '../../../../core/models/classification-decision-table.model';
import { CdtDecisionModelEntryComponent } from './cdt-decision-model-entry.component';
import { MAX_DECISION_QUESTIONS } from './question-name.util';

const CONFIGS = [
    { id: 7, custom_name: 'jev', provider: 'typesafe', model_name: 'typesafe/jev-1.14.0' },
    { id: 8, custom_name: 'clef', provider: 'cloudflare', model_name: 'cloudflare/clef' },
] as DecisionConfig[];

type Entry = PromptConfig & { id: string };

function entry(overrides: Partial<PromptConfig> = {}): Entry {
    return {
        id: 'company_check',
        prompt_text: '',
        llm_config: null,
        output_schema: null,
        result_variable: 'company_check',
        variable_mappings: {},
        kind: 'decision',
        decision_config: null,
        questions: {},
        input_map: {},
        ...overrides,
    };
}

describe('CdtDecisionModelEntryComponent', () => {
    let fixture: ComponentFixture<CdtDecisionModelEntryComponent>;
    let changes: Partial<PromptConfig>[];

    function mount(prompt: Entry = entry()): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: DecisionConfigStorageService,
                    useValue: { configs: signal(CONFIGS), getAllConfigs: () => of(CONFIGS) },
                },
                {
                    provide: FullLLMConfigService,
                    useValue: { fullLLMConfigs: signal([]), getFullLLMConfigs: () => of([]) },
                },
            ],
        });
        fixture = TestBed.createComponent(CdtDecisionModelEntryComponent);
        fixture.componentRef.setInput('prompt', prompt);
        changes = [];
        fixture.componentInstance.promptChange.subscribe((change) => changes.push(change));
        fixture.detectChanges();
    }

    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;

    function field<T extends HTMLElement>(selector: string): T {
        const found = host().querySelector<T>(selector);
        if (!found) throw new Error(`nothing matches ${selector}`);
        return found;
    }

    function typeInto(element: HTMLInputElement | HTMLTextAreaElement, value: string): void {
        element.value = value;
        element.dispatchEvent(new Event('input', { bubbles: true }));
        fixture.detectChanges();
    }

    function pressEnter(element: HTMLElement): void {
        element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
        fixture.detectChanges();
    }

    function pickOption(trigger: HTMLElement, optionName: string): void {
        trigger.click();
        fixture.detectChanges();
        const option = [...document.querySelectorAll<HTMLElement>('.selector__option')].find(
            (candidate) => candidate.textContent?.trim() === optionName
        );
        if (!option) throw new Error(`no option ${optionName}`);
        option.click();
        fixture.detectChanges();
    }

    /** The Decision model configuration field, found by its visible label. */
    function configField(): HTMLButtonElement {
        const label = [...host().querySelectorAll('span[id]')].find(
            (candidate) => candidate.textContent?.trim() === 'Decision model configuration'
        );
        if (!label) throw new Error('no label "Decision model configuration"');
        return field<HTMLButtonElement>(`button[aria-labelledby~="${label.id}"]`);
    }

    /** The model name and the config name a config is shown by. */
    function shownNames(element: Element): (string | undefined)[] {
        return ['.model-name', '.custom-name'].map((name) => element.querySelector(name)?.textContent?.trim());
    }

    function overlayButton(matches: (button: HTMLButtonElement) => boolean): HTMLButtonElement {
        const button = [...document.querySelectorAll<HTMLButtonElement>('.cdk-overlay-container button')].find(matches);
        if (!button) throw new Error('no such button in the open dropdown');
        return button;
    }

    function addQuestion(): void {
        const button = [...host().querySelectorAll('button')].find((candidate) =>
            candidate.textContent?.includes('Add question')
        );
        button!.click();
        fixture.detectChanges();
    }

    function lastQuestions(): unknown {
        return [...changes].reverse().find((change) => change.questions)?.questions;
    }

    afterEach(() => {
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => (element.innerHTML = ''));
    });

    beforeAll(() => {
        const scope = globalThis as unknown as { ResizeObserver?: unknown };
        scope.ResizeObserver ??= class {
            observe(): void {}
            unobserve(): void {}
            disconnect(): void {}
        };
    });

    it('emits a new question once it is complete, and the input map as a record of variable paths', () => {
        mount();

        addQuestion();
        typeInto(field('input[aria-label="Question name"]'), 'is_engineering');
        expect(lastQuestions()).toEqual({});
        typeInto(field('textarea'), 'Does the company build engineering products?');
        expect(lastQuestions()).toEqual({
            is_engineering: { type: 'noul', instructions: 'Does the company build engineering products?' },
        });

        typeInto(field('input[placeholder="Name"]'), 'company');
        typeInto(field('input[placeholder="all fields"]'), '.company_name');
        expect(changes[changes.length - 1]).toEqual({ input_map: { company: 'variables.company_name' } });
    });

    it('keeps sending the saved question while an edit is invalid, and sends the edit once valid', () => {
        const first = { type: 'noul', instructions: 'First?' } as const;
        const second = { type: 'noul', instructions: 'Second?' } as const;
        mount(entry({ questions: { a: first, b: second } }));
        const names = (): HTMLInputElement[] => [
            ...host().querySelectorAll<HTMLInputElement>('input[aria-label="Question name"]'),
        ];
        const instructions = (): HTMLTextAreaElement[] => [...host().querySelectorAll<HTMLTextAreaElement>('textarea')];

        typeInto(names()[1], 'class');
        expect(lastQuestions()).toEqual({ a: first, b: second });
        typeInto(names()[1], 'a');
        expect(lastQuestions()).toEqual({ a: first, b: second });
        typeInto(names()[1], 'b');

        typeInto(instructions()[0], '');
        expect(lastQuestions()).toEqual({ a: first, b: second });
        typeInto(instructions()[0], 'Really first?');
        expect(lastQuestions()).toEqual({ a: { type: 'noul', instructions: 'Really first?' }, b: second });
    });

    it.each([
        { id: 7, modelName: 'typesafe/jev-1.14.0', configName: 'jev' },
        { id: 8, modelName: 'cloudflare/clef', configName: 'clef' },
    ])('emits the config chosen by its model and name: $configName', ({ id, modelName, configName }) => {
        mount();

        configField().click();
        fixture.detectChanges();
        overlayButton((button) => shownNames(button).join(' | ') === `${modelName} | ${configName}`).click();

        expect(changes).toEqual([{ decision_config: id }]);
    });

    it('shows the selected config by its model and name, and emits no config once cleared', async () => {
        mount(entry({ decision_config: 7 }));
        await fixture.whenStable(); // ngModel writes the selection a tick later
        fixture.detectChanges();

        expect(shownNames(configField())).toEqual(['typesafe/jev-1.14.0', 'jev']);

        configField().click();
        fixture.detectChanges();
        overlayButton((button) => button.textContent?.trim() === 'Clear').click();

        expect(changes).toEqual([{ decision_config: null }]);
    });

    it('emits the result variable as it is typed', () => {
        mount();

        typeInto(field('input[placeholder="e.g. classification"]'), 'verdict');

        expect(changes).toEqual([{ result_variable: 'verdict' }]);
    });

    it('holds back the second of two new questions with the same name', () => {
        mount();

        for (const instructions of ['First?', 'Second?']) {
            addQuestion();
            const names = host().querySelectorAll<HTMLInputElement>('input[aria-label="Question name"]');
            const areas = host().querySelectorAll<HTMLTextAreaElement>('textarea');
            typeInto(names[names.length - 1], 'dup');
            typeInto(areas[areas.length - 1], instructions);
        }

        expect(lastQuestions()).toEqual({ dup: { type: 'noul', instructions: 'First?' } });
    });

    it('emits the meaning of true and false on a Noul question, and drops one that was cleared', () => {
        mount();
        addQuestion();
        typeInto(field('input[aria-label="Question name"]'), 'q');
        typeInto(field('textarea'), 'Is it?');

        typeInto(field('input[aria-label="True means"]'), 'yes');
        typeInto(field('input[aria-label="False means"]'), 'no');
        expect(lastQuestions()).toEqual({
            q: { type: 'noul', instructions: 'Is it?', criteria: { true: 'yes', false: 'no' } },
        });

        typeInto(field('input[aria-label="True means"]'), '');
        typeInto(field('input[aria-label="False means"]'), '');
        expect(lastQuestions()).toEqual({ q: { type: 'noul', instructions: 'Is it?' } });
    });

    it('emits a Choice question once it has two options', async () => {
        mount();
        addQuestion();
        typeInto(field('input[aria-label="Question name"]'), 'department');
        typeInto(field('textarea'), 'Which department?');

        pickOption(field('.question__type .selector__btn'), 'Choice');
        await fixture.whenStable();
        expect(lastQuestions()).toEqual({ department: { type: 'noul', instructions: 'Which department?' } });

        typeInto(field('input[aria-label="Option name, row 1"]'), 'eng');
        typeInto(field('input[aria-label="Option value, row 1"]'), 'Engineering');
        expect(lastQuestions()).toEqual({ department: { type: 'noul', instructions: 'Which department?' } });

        typeInto(field('input[aria-label="Option name, row 2"]'), 'ops');
        typeInto(field('input[aria-label="Option value, row 2"]'), 'Operations');

        expect(lastQuestions()).toEqual({
            department: {
                type: 'choice',
                instructions: 'Which department?',
                criteria: { eng: 'Engineering', ops: 'Operations' },
            },
        });
    });

    it('emits Score levels in the order they were added', () => {
        mount();
        addQuestion();
        typeInto(field('input[aria-label="Question name"]'), 'seniority');
        typeInto(field('textarea'), 'How senior?');
        pickOption(field('.question__type .selector__btn'), 'Score');

        for (const level of ['junior', 'mid', 'senior']) {
            const levelInput = field<HTMLInputElement>('input[placeholder="Add a level…"]');
            typeInto(levelInput, level);
            pressEnter(levelInput);
            if (level === 'junior') {
                expect(lastQuestions()).toEqual({ seniority: { type: 'noul', instructions: 'How senior?' } });
            }
        }

        expect(lastQuestions()).toEqual({
            seniority: { type: 'score', instructions: 'How senior?', criteria: ['junior', 'mid', 'senior'] },
        });
    });

    it('keeps sending the saved question when its type changes, until the new criteria are complete', () => {
        const saved = { type: 'choice', instructions: 'Which?', criteria: { a: 'A' } } as const;
        mount(entry({ questions: { q: saved } }));

        pickOption(field('.question__type .selector__btn'), 'Score');

        expect(lastQuestions()).toEqual({ q: saved });
    });

    it('sends the renamed question under the name another saved question had, in place of that one', () => {
        const first = { type: 'noul', instructions: 'First?' } as const;
        const second = { type: 'noul', instructions: 'Second?' } as const;
        mount(entry({ questions: { a: first, b: second } }));

        typeInto(field<HTMLInputElement>('input[aria-label="Question name"]'), 'b');

        expect(lastQuestions()).toEqual({ b: first });
    });

    it('removes a question the user deletes', () => {
        mount(entry({ questions: { q: { type: 'noul', instructions: 'Is it?' } } }));

        field<HTMLElement>('app-delete-button button').click();
        fixture.detectChanges();

        expect(lastQuestions()).toEqual({});
    });

    it('sends a loaded question back in the order it came, once an edit is reverted', () => {
        const loaded = { type: 'noul', criteria: { true: 'yes' }, instructions: 'Eng?' } as const;
        mount(entry({ questions: { q: loaded } }));

        typeInto(field('input[aria-label="True means"]'), 'yes!');
        typeInto(field('input[aria-label="True means"]'), 'yes');

        expect(JSON.stringify(lastQuestions())).toBe(JSON.stringify({ q: loaded }));
    });

    it('loads the stored input map and emits nothing before the user edits', () => {
        mount(entry({ input_map: { company: 'variables.company_name' } }));

        expect(field<HTMLInputElement>('input[placeholder="Name"]').value).toBe('company');
        expect(changes).toEqual([]);
    });

    it('stops adding questions at the 128th, and says why', () => {
        const questions = Object.fromEntries(
            Array.from({ length: 127 }, (_, index) => [`q${index}`, { type: 'noul', instructions: 'x' }])
        ) as Record<string, DecisionQuestion>;
        const addButton = (): HTMLButtonElement =>
            [...host().querySelectorAll('button')].find((candidate) =>
                candidate.textContent?.includes('Add question')
            )!;
        const tooltip = (): string =>
            fixture.debugElement.query(By.css('.add-question button')).injector.get(MatTooltip).message;

        mount(entry({ questions }));
        expect(addButton().disabled).toBe(false);
        expect(tooltip()).toBe('');

        addQuestion();
        expect(addButton().disabled).toBe(true);
        expect(tooltip()).toContain(String(MAX_DECISION_QUESTIONS));
    });
});
