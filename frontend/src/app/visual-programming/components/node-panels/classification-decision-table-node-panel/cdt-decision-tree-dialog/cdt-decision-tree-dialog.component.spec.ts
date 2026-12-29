import { InteractivityChecker } from '@angular/cdk/a11y';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { NO_ERRORS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FFlowModule, FZoomDirective } from '@foblex/flow';
import { NodeType } from '@shared/models';
import { Observable, of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import {
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CDT_EXPLANATION_LIMITS } from '../../../../core/constants/cdt-explanation-limits';
import { CdtExplainRequest, CdtExplainResponse } from '../../../../core/models/cdt-explain-api.model';
import { CdtExplanation, CdtExplanations } from '../../../../core/models/classification-decision-table.model';
import { ConditionGroup } from '../../../../core/models/decision-table.model';
import { ClassificationDecisionTableNodeModel } from '../../../../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../../../../core/providers/flow-editor-preview.token';
import { CdtExplainApiService } from '../../../../services/cdt-explain-api.service';
import { FlowService } from '../../../../services/flow.service';
import { SidePanelService } from '../../../../services/side-panel.service';
import { CdtDecisionTreeInput } from './cdt-decision-tree.model';
import { CdtDecisionTreeBlockComponent } from './cdt-decision-tree-block/cdt-decision-tree-block.component';
import { CdtDecisionTreeDialogComponent } from './cdt-decision-tree-dialog.component';
import { buildExplainStepKeys, explainStepFingerprint } from './cdt-explain.identity';
import { buildCdtExplainBlocks } from './cdt-explain.payload';

/**
 * The decision-tree dialog's Explain behaviour, through its real template: the
 * toolbar's Explain All, the canvas blocks' markers and the detail window.
 *
 * Foblex is stripped (its module and the zoom directive are removed and the
 * schema relaxed): jsdom cannot lay out its canvas, and nothing here depends on
 * one. So edges, fit-to-screen, zoom and centring a block are not covered. The
 * explanation store, `FlowService` and the read-only state are the real ones;
 * only the explain endpoint is a stub.
 */

const NODE_ID = 'table1';
const MODEL = 7;

function rule(overrides: Partial<ConditionGroup>): ConditionGroup {
    return {
        group_name: 'Rule',
        group_type: 'simple',
        expression: null,
        conditions: [],
        manipulation: null,
        next_node: null,
        dock_visible: true,
        continue_flag: true,
        ...overrides,
    };
}

const SAVED_ROWS: ConditionGroup[] = [
    rule({ group_name: 'Spam', route_code: 'spam', expression: 'score > 0.9', order: 1 }),
    rule({ group_name: 'Refund', route_code: 'refund', expression: "intent == 'refund'", order: 2 }),
    rule({ group_name: 'Urgent', route_code: 'urgent', expression: 'priority > 3', order: 3 }),
];

function input(overrides: Partial<CdtDecisionTreeInput> = {}): CdtDecisionTreeInput {
    return {
        nodeId: NODE_ID,
        backendId: 21,
        nodeName: 'Triage',
        preCode: '',
        postCode: '',
        preInputMap: {},
        postInputMap: {},
        preOutputVariablePath: null,
        postOutputVariablePath: null,
        prompts: {},
        rows: SAVED_ROWS,
        canvasRows: SAVED_ROWS,
        defaultNextNode: null,
        errorNextNode: null,
        connections: [],
        nodes: [],
        defaultLlmConfig: MODEL,
        llmConfigOptions: [{ id: MODEL, label: 'Fast', modelName: 'gpt-4o-mini', providerIcon: '', hasApiKey: true }],
        readOnly: false,
        ...overrides,
    };
}

function withExpression(rows: readonly ConditionGroup[], name: string, expression: string): ConditionGroup[] {
    return rows.map((row) => (row.group_name === name ? { ...row, expression } : row));
}

/** Past the stored text length limit by one character. */
const TOO_LONG = 't'.repeat(CDT_EXPLANATION_LIMITS.maxTextLength + 1);

/** The key and fingerprint the dialog files a rule's decision step under, for this input. */
function decisionStep(data: CdtDecisionTreeInput, name: string): { key: string; fingerprint: string } {
    const index = data.rows.findIndex((row) => row.group_name === name);
    const blockId = `row-${index}:decision`;
    const block = buildCdtExplainBlocks(data).get(blockId)!;
    return { key: buildExplainStepKeys(data).get(blockId)!, fingerprint: explainStepFingerprint(block) };
}

function stored(text: string, fingerprint: string): CdtExplanation {
    return { text, fingerprint, generatedBy: 'gpt-4o-mini' };
}

function explained(id: string, text: string): CdtExplainResponse['explanations'][number] {
    return { id, text, generated_by: 'gpt-4o-mini' };
}

function explainError(status: number, code: string, detail = 'Refused.'): HttpErrorResponse {
    return new HttpErrorResponse({
        status,
        error: {
            type: status >= 500 ? 'server_error' : 'client_error',
            errors: [{ code, detail, attr: null, context: null }],
        },
    });
}

describe('CdtDecisionTreeDialogComponent — explanations', () => {
    let fixture: ComponentFixture<CdtDecisionTreeDialogComponent>;
    let host: HTMLElement;
    let flowService: FlowService;
    let explainApi: { explain: ReturnType<typeof vi.fn> };
    let persistRequests: string[];

    beforeAll(() => {
        // The detail window measures its code block with a ResizeObserver; jsdom has none.
        const scope = globalThis as unknown as { ResizeObserver?: unknown };
        scope.ResizeObserver ??= class {
            observe(): void {}
            unobserve(): void {}
            disconnect(): void {}
        };
    });

    function mount(
        data: CdtDecisionTreeInput,
        nodeExplanations: CdtExplanations = {},
        options: { isPreview?: boolean; canReadLlmConfigs?: boolean } = {}
    ): void {
        TestBed.resetTestingModule();
        localStorage.clear();
        explainApi = { explain: vi.fn() };

        const canReadLlmConfigs = options.canReadLlmConfigs ?? true;
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DIALOG_DATA, useValue: data },
                {
                    provide: DialogRef,
                    // Opened with disableClose: it closes itself, one layer per Esc.
                    useValue: createFakeDialogRef({ disableClose: true }),
                },
                { provide: CdtExplainApiService, useValue: explainApi },
                { provide: FLOW_EDITOR_PREVIEW, useValue: options.isPreview ?? false },
                { provide: PermissionsService, useValue: { can: () => canReadLlmConfigs } },
            ],
        });
        TestBed.overrideComponent(CdtDecisionTreeDialogComponent, {
            remove: { imports: [FFlowModule, FZoomDirective] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        TestBed.overrideComponent(CdtDecisionTreeBlockComponent, {
            remove: { imports: [FFlowModule] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });

        flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [
                {
                    id: NODE_ID,
                    backendId: data.backendId,
                    type: NodeType.CLASSIFICATION_TABLE,
                    node_name: 'Triage',
                    data: { name: 'Triage', table: { condition_groups: [...data.rows] } },
                    explanations: nodeExplanations,
                } as unknown as ClassificationDecisionTableNodeModel,
            ],
            connections: [],
            storageFilePermissions: [],
        });
        persistRequests = [];
        TestBed.inject(SidePanelService).cdtExplanationsSaveRequest$.subscribe((nodeId) =>
            persistRequests.push(nodeId)
        );

        fixture = TestBed.createComponent(CdtDecisionTreeDialogComponent);
        host = fixture.nativeElement;
        fixture.detectChanges();
    }

    afterEach(() => {
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => (element.innerHTML = ''));
        localStorage.clear();
        vi.restoreAllMocks();
    });

    function blockTitled(title: string): HTMLElement {
        const block = [...host.querySelectorAll<HTMLElement>('app-cdt-decision-tree-block')].find(
            (candidate) => candidate.querySelector('.cdt-tree-block__title')?.textContent?.trim() === title
        );
        if (!block) throw new Error(`no block titled ${title}`);
        return block;
    }

    function openBlock(title: string): void {
        blockTitled(title).querySelector<HTMLElement>('.cdt-tree-block__body')!.click();
        fixture.detectChanges();
    }

    function detail(): HTMLElement | null {
        return host.querySelector<HTMLElement>('app-cdt-decision-tree-detail');
    }

    function detailText(): string {
        return detail()?.querySelector('.cdt-tree-detail__explanation')?.textContent?.trim() ?? '';
    }

    function clickExplainStep(): void {
        detail()!.querySelector<HTMLButtonElement>('.cdt-tree-detail__explain')!.click();
        fixture.detectChanges();
    }

    function clickExplainAll(): void {
        host.querySelector<HTMLButtonElement>('.cdt-tree__explain-all-run')!.click();
        fixture.detectChanges();
    }

    function isMarkedOutdated(title: string): boolean {
        return !!blockTitled(title).querySelector('.cdt-tree-block__outdated');
    }

    function nodeExplanations(): CdtExplanations {
        return (flowService.nodes()[0] as ClassificationDecisionTableNodeModel).explanations ?? {};
    }

    function sentBlockIds(call = 0): string[] {
        const request = explainApi.explain.mock.calls[call][1] as CdtExplainRequest;
        return request.blocks.map((block) => block.id);
    }

    describe('a read-only editor', () => {
        it('shows stored explanations and offers nothing to generate one', () => {
            const data = input({ readOnly: true });
            const spam = decisionStep(data, 'Spam');
            mount(data, { [spam.key]: stored('Bins spam', spam.fingerprint) });

            openBlock('Spam');

            expect(host.querySelector('.cdt-tree__explain-all')).toBeNull();
            expect(detail()?.querySelector('.cdt-tree-detail__explain')).toBeNull();
            expect(detailText()).toBe('Bins spam');
        });
    });

    // Explain mirrors the endpoint's own policy: it needs Flows:Update (the editor is
    // not read-only) and LLM_CONFIGS:Read (the organization's model configurations
    // are the ones the server runs on). Missing either hides the Explain controls.
    describe('Explain gating', () => {
        it('hides the Explain group when the caller has no LLM_CONFIGS:Read permission', () => {
            mount(input(), {}, { canReadLlmConfigs: false });

            expect(host.querySelector('.cdt-tree__explain-all')).toBeNull();
        });

        it('hides the Explain button in the detail window too when LLM_CONFIGS:Read is missing', () => {
            mount(input(), {}, { canReadLlmConfigs: false });

            openBlock('Spam');

            expect(detail()?.querySelector('.cdt-tree-detail__explain')).toBeNull();
        });
    });

    describe('Explain Step', () => {
        it('files the answer under the step, on the node, and asks for it to be persisted', () => {
            const data = input();
            mount(data);
            explainApi.explain.mockReturnValue(
                of({ explanations: [explained('row-0:decision', 'Bins spam')], failures: [] })
            );

            openBlock('Spam');
            clickExplainStep();

            expect(explainApi.explain).toHaveBeenCalledExactlyOnceWith(
                21,
                expect.objectContaining({ llm_config: MODEL })
            );
            expect(sentBlockIds()).toEqual(['row-0:decision']);
            expect(detailText()).toBe('Bins spam');
            const spam = decisionStep(data, 'Spam');
            expect(nodeExplanations()).toEqual({ [spam.key]: stored('Bins spam', spam.fingerprint) });
            expect(persistRequests).toEqual([NODE_ID]);
        });

        it('keeps an explanation too long to save off the node', () => {
            mount(input());
            explainApi.explain.mockReturnValue(
                of({ explanations: [explained('row-0:decision', TOO_LONG)], failures: [] })
            );

            openBlock('Spam');
            clickExplainStep();

            expect(nodeExplanations()).toEqual({});
            expect(persistRequests).toEqual([]);
        });

        it.each<[string, CdtDecisionTreeInput]>([
            ['a table the server has not got', input({ backendId: null })],
            ['no model on the table or a prompt', input({ defaultLlmConfig: null })],
        ])('sends nothing for %s', (_case, data) => {
            mount(data);

            openBlock('Spam');
            clickExplainStep();

            expect(explainApi.explain).not.toHaveBeenCalled();
        });

        it.each<[string, CdtDecisionTreeInput['llmConfigOptions']]>([
            [
                'listed without a key — a keyless provider needs none',
                [{ ...input().llmConfigOptions[0], hasApiKey: false }],
            ],
            ['the picker does not list', []],
        ])('still asks with a model %s, leaving the verdict to the endpoint', (_case, llmConfigOptions) => {
            mount(input({ llmConfigOptions }));
            explainApi.explain.mockReturnValue(of({ explanations: [], failures: [] }));

            openBlock('Spam');
            clickExplainStep();

            expect(explainApi.explain).toHaveBeenCalledExactlyOnceWith(
                21,
                expect.objectContaining({ llm_config: MODEL })
            );
        });

        it('keeps the stored copy when the model refuses a new one', () => {
            const data = input();
            const spam = decisionStep(data, 'Spam');
            mount(data, { [spam.key]: stored('Bins spam', spam.fingerprint) });
            explainApi.explain.mockReturnValue(
                of({ explanations: [], failures: [{ id: 'row-0:decision', detail: 'Refused by the model.' }] })
            );

            openBlock('Spam');
            clickExplainStep();

            expect(nodeExplanations()[spam.key]).toEqual(stored('Bins spam', spam.fingerprint));
        });

        it('files an answer under the id it carries, not under whichever block is open', () => {
            const data = input();
            mount(data);
            const response = new Subject<CdtExplainResponse>();
            explainApi.explain.mockReturnValue(response);

            openBlock('Spam');
            clickExplainStep();
            openBlock('Refund');
            response.next({ explanations: [explained('row-0:decision', 'Bins spam')], failures: [] });
            response.complete();
            fixture.detectChanges();

            const spam = decisionStep(data, 'Spam');
            expect(nodeExplanations()).toEqual({ [spam.key]: stored('Bins spam', spam.fingerprint) });
        });
    });

    describe('Explain All', () => {
        /** Spam is current, Refund is outdated, Urgent has none; post-computation is drawn twice. */
        function mountMixed(): CdtDecisionTreeInput {
            const data = input({ postCode: 'result = 1' });
            const spam = decisionStep(data, 'Spam');
            const refund = decisionStep(data, 'Refund');
            mount(data, {
                [spam.key]: stored('Bins spam', spam.fingerprint),
                [refund.key]: stored('Old refund text', 'an-older-fingerprint'),
            });
            return data;
        }

        function toggleOutdatedOnly(): void {
            host.querySelector<HTMLElement>('.cdt-tree__explain-all-menu')!.click();
            fixture.detectChanges();
            const toggle = document.querySelector<HTMLElement>(
                '.cdt-tree-explain-menu__toggle input, .cdt-tree-explain-menu__toggle [role="checkbox"]'
            );
            if (!toggle) throw new Error('no outdated-only toggle in the menu');
            toggle.click();
            fixture.detectChanges();
        }

        /** Answered at once: the chunks run one after another, so a pending one would hide the next. */
        function answerEveryChunk(): void {
            explainApi.explain.mockImplementation(
                (_id: number, request: CdtExplainRequest): Observable<CdtExplainResponse> =>
                    of({ explanations: request.blocks.map((block) => explained(block.id, 'text')), failures: [] })
            );
        }

        function askedBlockIds(): string[] {
            return explainApi.explain.mock.calls.flatMap((_, call) => sentBlockIds(call)).sort();
        }

        it('asks about every step without an up-to-date explanation — missing or outdated — the twice-drawn one once', () => {
            mountMixed();
            answerEveryChunk();

            clickExplainAll();

            // Spam is current and left alone; Refund is outdated; Urgent and the post step have none.
            expect(askedBlockIds()).toEqual(['exit:default:post', 'row-1:decision', 'row-2:decision']);
        });

        it('files each answer under the step’s current fingerprint, so a second press asks nothing', () => {
            const data = mountMixed();
            answerEveryChunk();

            clickExplainAll();

            const refund = decisionStep(data, 'Refund');
            expect(nodeExplanations()[refund.key]).toEqual(stored('text', refund.fingerprint));
            explainApi.explain.mockClear();
            clickExplainAll();
            expect(explainApi.explain).not.toHaveBeenCalled();
        });

        it('with "outdated only", asks only about steps whose explanation went stale', () => {
            mountMixed();
            explainApi.explain.mockReturnValue(new Subject());

            toggleOutdatedOnly();
            clickExplainAll();

            expect(explainApi.explain).toHaveBeenCalledTimes(1);
            expect(sentBlockIds()).toEqual(['row-1:decision']);
        });

        it('on Stop, puts back the stored text of a pending step', () => {
            const data = mountMixed();
            explainApi.explain.mockReturnValue(new Subject());
            toggleOutdatedOnly();
            clickExplainAll();

            host.querySelector<HTMLButtonElement>('.cdt-tree__explain-all-stop')!.click();
            fixture.detectChanges();

            const refund = decisionStep(data, 'Refund');
            expect(nodeExplanations()[refund.key]).toEqual(stored('Old refund text', 'an-older-fingerprint'));
            openBlock('Refund');
            expect(detailText()).toBe('Old refund text');
        });

        it('keeps what the chunks before a failed one explained, and the failed chunk writes nothing', () => {
            mountMixed();
            explainApi.explain
                .mockImplementationOnce(
                    (_id: number, request: CdtExplainRequest): Observable<CdtExplainResponse> =>
                        of({
                            explanations: request.blocks.map((block) => explained(block.id, `text for ${block.id}`)),
                            failures: [],
                        })
                )
                .mockReturnValueOnce(throwError(() => explainError(404, 'cdt_explain_llm_config_not_found')));

            clickExplainAll();

            expect(explainApi.explain).toHaveBeenCalledTimes(2);
            const [firstId] = sentBlockIds(0);
            const stepKeys = buildExplainStepKeys(input({ postCode: 'result = 1' }));
            expect(nodeExplanations()[stepKeys.get(firstId)!]?.text).toBe(`text for ${firstId}`);
            expect(sentBlockIds(1)).toEqual(['row-1:decision', 'row-2:decision']);
            expect(nodeExplanations()[stepKeys.get('row-1:decision')!]?.text).toBe('Old refund text');
            expect(nodeExplanations()[stepKeys.get('row-2:decision')!]).toBeUndefined();
        });
    });

    // A rule with no condition is drawn as "always matches" and cannot be opened, so
    // Explain must not pay for text about it that nobody can read.
    describe('a rule that always matches', () => {
        /** Spam has a condition; Catch-all has none. */
        function withCatchAll(): CdtDecisionTreeInput {
            const rows = [
                rule({ group_name: 'Spam', route_code: 'spam', expression: 'score > 0.9', order: 1 }),
                rule({ group_name: 'Catch-all', route_code: 'other', expression: null, order: 2 }),
            ];
            return input({ rows, canvasRows: rows });
        }

        it('is left out of Explain All', () => {
            mount(withCatchAll());
            explainApi.explain.mockReturnValue(new Subject());

            clickExplainAll();

            expect(explainApi.explain).toHaveBeenCalledTimes(1);
            expect(sentBlockIds()).toEqual(['row-0:decision']);
        });

        it('keeps text stored from when it had a condition through a write elsewhere on the table', () => {
            const data = withCatchAll();
            const catchAllKey = buildExplainStepKeys(data).get('row-1:decision')!;
            mount(data, { [catchAllKey]: stored('Catches the rest', 'from-when-it-had-a-condition') });
            explainApi.explain.mockReturnValue(
                of({ explanations: [explained('row-0:decision', 'Bins spam')], failures: [] })
            );

            openBlock('Spam');
            clickExplainStep();

            expect(nodeExplanations()[catchAllKey]?.text).toBe('Catches the rest');
        });
    });

    // An explanation keeps the fingerprint of the content it explained. Generated against
    // edits that never get saved, or against content that changes later, it must read as
    // outdated against what is there now.
    describe('outdated after the table moves on', () => {
        function explainSpam(data: CdtDecisionTreeInput): CdtExplanations {
            mount(data);
            explainApi.explain.mockReturnValue(
                of({ explanations: [explained('row-0:decision', 'Bins spam')], failures: [] })
            );
            openBlock('Spam');
            clickExplainStep();
            return nodeExplanations();
        }

        it('is not outdated when the dialog reopens over the content it explained', () => {
            const data = input();
            const persisted = explainSpam(data);

            mount(data, persisted);

            expect(isMarkedOutdated('Spam')).toBe(false);
        });

        it('is outdated once the unsaved edits it explained are discarded', () => {
            const persisted = explainSpam(input({ rows: withExpression(SAVED_ROWS, 'Spam', 'score > 0.5') }));

            mount(input(), persisted);

            expect(isMarkedOutdated('Spam')).toBe(true);
        });

        it('is outdated once the step changes after it was explained, and only that step', () => {
            const persisted = explainSpam(input());

            mount(input({ rows: withExpression(SAVED_ROWS, 'Spam', 'score > 0.99') }), persisted);

            expect(isMarkedOutdated('Spam')).toBe(true);
            expect(isMarkedOutdated('Refund')).toBe(false);
        });
    });

    // Opened with disableClose, the dialog handles Esc itself: one Esc closes only the innermost layer.
    describe('dismissing its layers', () => {
        function dialogRef(): FakeDialogRef {
            return TestBed.inject(DialogRef) as unknown as FakeDialogRef;
        }

        function pressEscape(): void {
            dialogRef().keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
            fixture.detectChanges();
        }

        function searchBox(): HTMLInputElement | null {
            return host.querySelector<HTMLInputElement>('.cdt-tree__search-input');
        }

        function isSearchDropdownOpen(): boolean {
            return !!document.querySelector('app-cdt-decision-tree-search');
        }

        async function expandSearch(): Promise<void> {
            host.querySelector<HTMLButtonElement>('.cdt-tree__search-toggle')!.click();
            fixture.detectChanges();
            // The box renders first; the dropdown opens after that render.
            await fixture.whenStable();
            fixture.detectChanges();
        }

        function isExplainMenuOpen(): boolean {
            return !!document.querySelector('.cdt-tree-explain-menu');
        }

        it('closes the search dropdown, then the search box, then the dialog, one Esc each', async () => {
            mount(input());
            await expandSearch();
            expect(isSearchDropdownOpen()).toBe(true);

            pressEscape();
            expect(isSearchDropdownOpen()).toBe(false);
            expect(searchBox()).not.toBeNull();
            expect(dialogRef().close).not.toHaveBeenCalled();

            pressEscape();
            expect(searchBox()).toBeNull();
            expect(dialogRef().close).not.toHaveBeenCalled();

            pressEscape();
            expect(dialogRef().close).toHaveBeenCalledOnce();
        });

        /** A real click: CDK tells an outside click from the pointerdown that starts it. */
        function clickOutside(target: HTMLElement): void {
            target.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
            target.focus();
            target.click();
            fixture.detectChanges();
        }

        function searchCount(): string {
            return host.querySelector('.cdt-tree__search-count')?.textContent?.trim() ?? '';
        }

        function chevron(): HTMLButtonElement {
            return host.querySelector<HTMLButtonElement>('.cdt-tree__explain-all-menu')!;
        }

        function openExplainMenuFrom(button: HTMLButtonElement): void {
            button.click();
            fixture.detectChanges();
        }

        // The panels open over a canvas and toolbar that stay usable: a backdrop would eat the first click on them.
        it('steps to the next match on the first click while the search dropdown is open', async () => {
            mount(input());
            await expandSearch();
            const box = searchBox()!;
            box.value = 'r';
            box.dispatchEvent(new Event('input'));
            box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
            fixture.detectChanges();
            box.click();
            fixture.detectChanges();
            expect(isSearchDropdownOpen()).toBe(true);
            expect(searchCount()).toMatch(/^1 \/ [2-9]/);
            // jsdom does no hit testing: a backdrop over the toolbar is what would take this click in a browser.
            expect(document.querySelector('.cdk-overlay-backdrop')).toBeNull();

            clickOutside(host.querySelector<HTMLButtonElement>('[aria-label="Next match"]')!);

            expect(searchCount()).toMatch(/^2 \//);
        });

        it('closes the search dropdown on a click on a block and leaves the focus on that block', async () => {
            mount(input());
            await expandSearch();
            const block = blockTitled('Spam').querySelector<HTMLElement>('.cdt-tree-block__body')!;

            clickOutside(block);

            expect(isSearchDropdownOpen()).toBe(false);
            expect(document.activeElement).toBe(block);
            expect(dialogRef().close).not.toHaveBeenCalled();
        });

        it('reopens a closed search dropdown from the search icon, and collapses the box when it is open', async () => {
            mount(input());
            await expandSearch();
            pressEscape();
            expect(isSearchDropdownOpen()).toBe(false);
            const toggle = host.querySelector<HTMLButtonElement>('.cdt-tree__search-toggle')!;

            clickOutside(toggle);
            expect(isSearchDropdownOpen()).toBe(true);

            clickOutside(toggle);
            expect(searchBox()).toBeNull();
            expect(isSearchDropdownOpen()).toBe(false);
        });

        it('moves the model menu to the other chevron, and closes it from the chevron that opened it', () => {
            mount(input());
            openBlock('Spam');
            const stepChevron = detail()!.querySelector<HTMLButtonElement>('.cdt-tree-detail__explain-menu')!;
            openExplainMenuFrom(chevron());

            clickOutside(stepChevron);
            expect(isExplainMenuOpen()).toBe(true);

            clickOutside(stepChevron);
            expect(isExplainMenuOpen()).toBe(false);
        });

        // The menu gives the focus back to its chevron only when the focus went with it.
        it('closes the model menu on a click into the search box and keeps the focus in the box', async () => {
            mount(input());
            await expandSearch();
            openExplainMenuFrom(chevron());
            expect(isExplainMenuOpen()).toBe(true);
            // jsdom does no hit testing: a backdrop over the toolbar is what would take this click in a browser.
            expect(document.querySelector('.cdk-overlay-backdrop')).toBeNull();

            clickOutside(searchBox()!);

            expect(isExplainMenuOpen()).toBe(false);
            expect(document.activeElement).toBe(searchBox());
        });

        // Keyboard users would otherwise stay on the chevron, with the menu out of reach.
        it('moves the focus to the first model when the model menu opens', async () => {
            // jsdom lays nothing out, so CDK would count every item as hidden and focus none of them.
            vi.spyOn(InteractivityChecker.prototype, 'isVisible').mockReturnValue(true);
            vi.spyOn(InteractivityChecker.prototype, 'isTabbable').mockImplementation(
                (element) => !(element as HTMLButtonElement).disabled
            );
            mount(input());
            chevron().focus();

            openExplainMenuFrom(chevron());
            await fixture.whenStable();

            expect(document.activeElement).toBe(document.querySelector('.cdt-tree-explain-menu__item'));
        });

        it.each<[string, (item: HTMLButtonElement) => void]>([
            [
                'Escape',
                (item) =>
                    item.dispatchEvent(
                        new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
                    ),
            ],
            ['a pick', (item) => item.click()],
        ])('gives the focus back to the chevron when %s closes the model menu', (_case, closeMenu) => {
            mount(input());
            openExplainMenuFrom(chevron());
            const item = document.querySelector<HTMLButtonElement>('.cdt-tree-explain-menu__item')!;
            item.focus();

            closeMenu(item);
            fixture.detectChanges();

            expect(isExplainMenuOpen()).toBe(false);
            expect(document.activeElement).toBe(chevron());
            expect(dialogRef().close).not.toHaveBeenCalled();
        });
    });
});
