import { DIALOG_DATA } from '@angular/cdk/dialog';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ActivePermissions, ResourceCode } from '@shared/models';
import { MonacoEditorModule, provideMonacoEditor } from 'ngx-monaco-editor-v2';
import { Subject } from 'rxjs';

import { ImportResult } from '../../../../core/models/import-result.model';
import {
    FlowNodeReviewItem,
    ImportReviewDialogData,
    InspectedSecrets,
    ModelConfigReviewItem,
    PythonCodeToolReviewItem,
    ReviewItem,
    ReviewPythonCode,
} from '../../../../core/models/review-item.model';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import {
    clickBackdrop,
    createFakeDialogRef,
    FakeDialogRef,
    pressEscape,
    provideFakeDialogRef,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { RuffDiagnosticsService } from '../../../../shared/ruff-linter/services/ruff-diagnostics.service';
import { RuffWasmService } from '../../../../shared/ruff-linter/services/ruff-wasm.service';
import { CodeEditorComponent } from '../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { ImportReviewDialogComponent } from './import-review-dialog.component';

// jsdom has no ResizeObserver; the overflow directive behind <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('ImportReviewDialogComponent', () => {
    let importResponse$: Subject<ImportResult>;
    let dialogRef: FakeDialogRef;
    let fixture: ComponentFixture<ImportReviewDialogComponent>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        importResponse$ = new Subject<ImportResult>();
        dialogRef = createFakeDialogRef();
        const data: ImportReviewDialogData = {
            importResult: {},
            // Nothing to review, so Import imports at once.
            reviewItems: [],
            allFlowNodes: {},
            importFn: () => importResponse$,
            secretOutcomes: {},
            createsMissingSecrets: false,
        };
        TestBed.configureTestingModule({
            providers: [
                provideFakeDialogRef(dialogRef),
                { provide: DIALOG_DATA, useValue: data },
                { provide: ToastService, useValue: { error: vi.fn() } },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
            ],
        });
        fixture = TestBed.createComponent(ImportReviewDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function importButton(): HTMLButtonElement {
        const buttons = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('header button')
        );
        return buttons.find((button) => /Import/.test(button.textContent ?? ''))!;
    }

    it('stays open, keeping the review, and lets the user import again when the import ends without a result', () => {
        importButton().click();
        fixture.detectChanges();
        expect(importButton().disabled).toBe(true);
        // A dialog closed mid-import would drop its outcome.
        pressEscape(dialogRef);
        clickBackdrop(dialogRef);
        expect(dialogRef.close).not.toHaveBeenCalled();

        importResponse$.complete();
        fixture.detectChanges();

        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(importButton().disabled).toBe(false);
        pressEscape(dialogRef);
        expect(dialogRef.close).toHaveBeenCalledOnce();
    });
});

describe('ImportReviewDialogComponent secrets the code names', () => {
    const PYTHON_CODE: ReviewPythonCode = {
        code: 'def main(): pass',
        entrypoint: 'main',
        libraries: '',
        global_kwargs: {},
    };

    function toolItem(secretNames: string[]): PythonCodeToolReviewItem {
        return {
            kind: 'python_code_tool',
            name: 'Reader tool',
            description: null,
            python_code: PYTHON_CODE,
            variables: [],
            secret_names: secretNames,
        };
    }

    /** The inspect response gives a flow node's names per code field: `{ python_code: [...] }`. */
    function perField(namesByField: Record<string, string[]>): FlowNodeReviewItem['secret_names'] {
        return namesByField as unknown as FlowNodeReviewItem['secret_names'];
    }

    function flowNodeItem(secretNames: string[]): FlowNodeReviewItem {
        return {
            kind: 'flow_node',
            flow_name: 'Billing',
            node_id: 7,
            node_name: 'Fetch',
            node_type: 'PythonNode',
            python_code: PYTHON_CODE,
            secret_names: perField({ python_code: secretNames }),
        };
    }

    function decisionTableItem(): FlowNodeReviewItem {
        return {
            kind: 'flow_node',
            flow_name: 'Billing',
            node_id: 8,
            node_name: 'Route',
            node_type: 'ClassificationDecisionTableNode',
            pre_python_code: PYTHON_CODE,
            post_python_code: PYTHON_CODE,
            expressions: [{ label: 'Condition: big', code: "variables['amount'] > 100" }],
            secret_names: perField({ pre_python_code: ['CDT_KEY'], post_python_code: ['API_KEY', 'CDT_KEY'] }),
        };
    }

    /** A model config naming org secrets in its settings: the file decides them, but they are no code. */
    function modelConfigItem(): ModelConfigReviewItem {
        return {
            kind: 'llm_config',
            file_index: 0,
            name: 'Main model',
            provider_name: 'openai',
            model_name: 'gpt-4o',
            model_is_url: false,
            connection: {},
            secret_names: ['OPENAI_KEY'],
        };
    }

    /** Outcomes known for none of the names, and placeholders created: names show bare and no note. */
    const NOTHING_INSPECTED: InspectedSecrets = { secretOutcomes: {}, createsMissingSecrets: true };

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** The preview of a file with one flow and one Python tool: two cards, so the Import Summary row shows its cards. */
    function previewOfFlowAndTool(): ImportResult {
        return {
            Flow: {
                total: 1,
                created: { count: 1, items: [{ id: 1, name: 'Billing' }] },
                reused: { count: 0, items: [] },
            },
            PythonCodeTool: {
                total: 1,
                created: { count: 1, items: [{ id: 2, name: 'Clerk' }] },
                reused: { count: 0, items: [] },
            },
        };
    }

    function render(
        reviewItems: ReviewItem[],
        inspected: InspectedSecrets = NOTHING_INSPECTED,
        importResult: ImportResult = {},
        beforeCreate: () => void = () => {}
    ): { host: HTMLElement; fixture: ComponentFixture<ImportReviewDialogComponent> } {
        const data: ImportReviewDialogData = {
            importResult,
            reviewItems,
            allFlowNodes: {},
            importFn: () => new Subject<ImportResult>(),
            ...inspected,
        };
        TestBed.configureTestingModule({
            providers: [
                provideFakeDialogRef(),
                { provide: DIALOG_DATA, useValue: data },
                { provide: ToastService, useValue: { error: vi.fn() } },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
                {
                    provide: ProfileService,
                    useValue: { currentUserSignal: signal({ id: 1, preferences: { code: {} } }) },
                },
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
                // Voice is off: it hides only the voice tabs of the recycle bin, never the Secrets tab.
                { provide: ConfigService, useValue: { isRealtimeEnabled: false } },
                // The editor module stays in the dialog's standalone injector; it needs its config to resolve.
                provideMonacoEditor(),
            ],
        });
        // Monaco does not run in jsdom: the code editor renders its host element as an unknown custom element.
        TestBed.overrideComponent(CodeEditorComponent, {
            remove: { imports: [MonacoEditorModule, FormsModule] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        beforeCreate();
        const fixture = TestBed.createComponent(ImportReviewDialogComponent);
        fixture.detectChanges();
        return { host: fixture.nativeElement as HTMLElement, fixture };
    }

    function normalized(element: Element | null): string {
        return (element?.textContent ?? '').replace(/\s+/g, ' ').trim();
    }

    function secretsRow(host: HTMLElement): string {
        return normalized(host.querySelector('[data-test="review-item-secret-names"]'));
    }

    /** What the secrets row shows after its "Secrets:" label. */
    function secretsShown(host: HTMLElement): string {
        return secretsRow(host).replace(/^Secrets:\s*/, '');
    }

    it.each([
        { item: 'a custom tool', reviewItem: toolItem(['OPENAI_KEY', 'SLACK_TOKEN']) },
        { item: 'a flow node', reviewItem: flowNodeItem(['OPENAI_KEY', 'SLACK_TOKEN']) },
    ])('names the secrets $item reads', ({ reviewItem }) => {
        const { host } = render([reviewItem]);

        const rowText = secretsRow(host);
        expect(rowText).toContain('Secrets');
        expect(rowText).toContain('OPENAI_KEY, SLACK_TOKEN');
    });

    it.each([
        { item: 'a custom tool', reviewItem: toolItem([]) },
        { item: 'a flow node', reviewItem: flowNodeItem([]) },
    ])('shows no secrets row for $item that reads none', ({ reviewItem }) => {
        const { host } = render([reviewItem]);

        expect(host.querySelector('[data-test="review-item-secret-names"]')).toBeNull();
    });

    it("names only the secrets of the Classification Decision Table's code tab being viewed", () => {
        const { host, fixture } = render([decisionTableItem()]);

        expect(secretsRow(host)).toContain('CDT_KEY');
        expect(secretsRow(host)).not.toContain('API_KEY');

        openCodeTab(host, fixture, 'Post');

        expect(secretsRow(host)).toContain('API_KEY, CDT_KEY');

        // The expressions declare no secrets: the names of the code tabs must not follow the user there.
        openCodeTab(host, fixture, 'Expressions');

        expect(host.querySelector('[data-test="review-item-secret-names"]')).toBeNull();
    });

    function openCodeTab(
        host: HTMLElement,
        fixture: ComponentFixture<ImportReviewDialogComponent>,
        labelStart: string
    ): void {
        const tab = Array.from(host.querySelectorAll<HTMLButtonElement>('.code-editor-tab')).find((candidate) =>
            normalized(candidate).startsWith(labelStart)
        );
        tab!.click();
        fixture.detectChanges();
    }

    it("shows the bare name in the code's secrets row, not what the import will do with it", () => {
        const { host } = render([toolItem(['LIVE_KEY'])], {
            secretOutcomes: { LIVE_KEY: 'in_recycle_bin' },
            createsMissingSecrets: true,
        });

        expect(secretsShown(host)).toBe('LIVE_KEY');
    });

    /** The Import Summary card labelled `label`, or undefined when there is none. */
    function summaryCard(host: HTMLElement, label: string): Element | undefined {
        return Array.from(host.querySelectorAll('.summary-list .summary-item')).find(
            (card) => normalized(card.querySelector('.summary-label')).replace(/^\d+\s*/, '') === label
        );
    }

    function summaryTotal(host: HTMLElement): string {
        return normalized(host.querySelector('.summary-title .summary-count'));
    }

    /** The rows of the dialog's Secret section: each name, and the text of its outcome pill (null without one). */
    function secretRows(host: HTMLElement): { name: string; outcome: string | null }[] {
        const section = host.querySelector('[data-test="review-secrets-section"]');
        return Array.from(section?.querySelectorAll('[data-test="review-secret-row"]') ?? []).map((row) => {
            const pill = row.querySelector('[data-test="review-secret-outcome"]');
            const outcome = pill ? normalized(pill) : null;
            const rowText = normalized(row);
            const name = outcome === null ? rowText : rowText.slice(0, rowText.length - outcome.length).trim();
            return { name, outcome };
        });
    }

    it.each([
        { outcome: 'bound', pill: 'Exists' },
        { outcome: 'created', pill: 'Will be created' },
        { outcome: 'not_found', pill: 'Not bound: no secret with this name' },
        { outcome: 'in_recycle_bin', pill: 'Not bound: in recycle bin' },
        { outcome: 'invalid_name', pill: 'Not bound: name not allowed' },
        { outcome: 'not_referenceable', pill: 'Not bound: not allowed for this credential' },
        // A newer server may send an outcome this frontend does not know yet.
        { outcome: 'quarantined', pill: null },
    ])('lists a secret in the Secret section with what the import will do with it: $outcome', ({ outcome, pill }) => {
        const { host } = render(
            [toolItem(['LIVE_KEY'])],
            { secretOutcomes: { LIVE_KEY: outcome }, createsMissingSecrets: true },
            previewOfFlowAndTool()
        );

        expect(secretRows(host)).toEqual([{ name: 'LIVE_KEY', outcome: pill }]);
    });

    describe('a binned secret links to its recycle-bin tab', () => {
        const BINNED_NAME = 'my key&x';
        const SECRETS_READ = { [ResourceCode.Secrets]: [ActionCode.Read] };
        // The caller holds other permissions, only not READ on secrets: the Secrets recycle-bin tab is hidden.
        const NO_SECRETS_READ = {
            [ResourceCode.Flows]: [ActionCode.Read],
            [ResourceCode.Secrets]: [ActionCode.Update],
        };

        function signIn(permissions: Partial<Record<ResourceCode, ActionCode[]>>): void {
            TestBed.inject(PermissionsService).setActivePermissions({
                org_id: 1,
                is_superadmin: false,
                role: null,
                permissions: permissions as ActivePermissions['permissions'],
            });
        }

        function renderBinned(
            outcomes: Record<string, string> | null,
            beforeCreate: () => void = () => {}
        ): { host: HTMLElement; fixture: ComponentFixture<ImportReviewDialogComponent> } {
            return render(
                [toolItem([BINNED_NAME])],
                { secretOutcomes: outcomes, createsMissingSecrets: true },
                previewOfFlowAndTool(),
                beforeCreate
            );
        }

        function renderSignedIn(
            outcomes: Record<string, string> | null,
            permissions: Partial<Record<ResourceCode, ActionCode[]>>
        ): HTMLElement {
            return renderBinned(outcomes, () => signIn(permissions)).host;
        }

        function secretRow(host: HTMLElement): Element {
            const rows = host.querySelectorAll('[data-test="review-secrets-section"] [data-test="review-secret-row"]');
            expect(rows).toHaveLength(1);
            return rows[0];
        }

        /** The anchor the recycle-bin go-to button renders in the row, or null when the row has none. */
        function recycleBinLink(row: Element): HTMLAnchorElement | null {
            return row.querySelector<HTMLAnchorElement>('[data-test="review-secret-recycle-bin-link"] a');
        }

        it('shows the name as plain text followed by a link to the Secrets tab of the recycle bin, searched to it, in a new tab', () => {
            const row = secretRow(renderSignedIn({ [BINNED_NAME]: 'in_recycle_bin' }, SECRETS_READ));

            const link = recycleBinLink(row);
            expect(link).not.toBeNull();
            expect(link!.getAttribute('href')).toBe('/recycle-bin/secrets?search=my%20key%26x');
            expect(link!.getAttribute('target')).toBe('_blank');
            expect(link!.getAttribute('rel')).toBe('noopener noreferrer');
            expect(normalized(row).startsWith(BINNED_NAME)).toBe(true);
            expect(normalized(link)).not.toContain(BINNED_NAME);
            expect(row.querySelector('[data-test="review-secret-outcome"]')).not.toBeNull();
        });

        it('shows the link once READ on secrets loads after the dialog opened', () => {
            const { host, fixture } = renderBinned({ [BINNED_NAME]: 'in_recycle_bin' });
            expect(recycleBinLink(secretRow(host))).toBeNull();

            signIn(SECRETS_READ);
            fixture.detectChanges();

            expect(recycleBinLink(secretRow(host))?.getAttribute('href')).toBe(
                '/recycle-bin/secrets?search=my%20key%26x'
            );
        });

        it.each<{
            case: string;
            outcomes: Record<string, string>;
            permissions: Partial<Record<ResourceCode, ActionCode[]>>;
        }>([
            {
                case: 'binned, for a caller who may not see the Secrets recycle-bin tab',
                outcomes: { [BINNED_NAME]: 'in_recycle_bin' },
                permissions: NO_SECRETS_READ,
            },
            { case: 'bound', outcomes: { [BINNED_NAME]: 'bound' }, permissions: SECRETS_READ },
            { case: 'not found', outcomes: { [BINNED_NAME]: 'not_found' }, permissions: SECRETS_READ },
        ])('shows the plain name with its outcome and no link: $case', ({ outcomes, permissions }) => {
            const row = secretRow(renderSignedIn(outcomes, permissions));

            expect(row.querySelector('[data-test="review-secret-recycle-bin-link"]')).toBeNull();
            expect(row.querySelector('a')).toBeNull();
            expect(normalized(row).startsWith(BINNED_NAME)).toBe(true);
            expect(row.querySelector('[data-test="review-secret-outcome"]')).not.toBeNull();
        });

        it('shows the plain name and no link when the outcomes are not known', () => {
            const row = secretRow(renderSignedIn(null, SECRETS_READ));

            expect(row.querySelector('[data-test="review-secret-recycle-bin-link"]')).toBeNull();
            expect(row.querySelector('a')).toBeNull();
            expect(normalized(row)).toBe(BINNED_NAME);
        });
    });

    it('lists exactly the names the outcomes cover, sorted, with a card counting them in the Import Summary total', () => {
        // The backend leaves out REUSED_KEY: the tool reading it is reused, so the import binds nothing for it.
        const { host } = render(
            [toolItem(['ZETA_KEY', 'REUSED_KEY']), flowNodeItem(['ALPHA_KEY'])],
            { secretOutcomes: { ZETA_KEY: 'bound', ALPHA_KEY: 'created' }, createsMissingSecrets: true },
            previewOfFlowAndTool()
        );

        expect(secretRows(host)).toEqual([
            { name: 'ALPHA_KEY', outcome: 'Will be created' },
            { name: 'ZETA_KEY', outcome: 'Exists' },
        ]);
        const card = summaryCard(host, 'Secret');
        expect(card).toBeDefined();
        expect(normalized(card!.querySelector('.summary-count'))).toBe('2');
        expect(summaryTotal(host)).toBe('4');
    });

    it('without outcomes lists each name the reviewed code declares once, sorted, without a pill', () => {
        const { host } = render(
            [toolItem(['ZETA_KEY', 'ALPHA_KEY']), toolItem(['ZETA_KEY']), decisionTableItem(), modelConfigItem()],
            { secretOutcomes: null, createsMissingSecrets: true },
            previewOfFlowAndTool()
        );

        // OPENAI_KEY is named by the model config only: no code the import binds.
        expect(secretRows(host)).toEqual([
            { name: 'ALPHA_KEY', outcome: null },
            { name: 'API_KEY', outcome: null },
            { name: 'CDT_KEY', outcome: null },
            { name: 'ZETA_KEY', outcome: null },
        ]);
        expect(normalized(summaryCard(host, 'Secret')?.querySelector('.summary-count') ?? null)).toBe('4');
        expect(summaryTotal(host)).toBe('6');
    });

    it.each<{ case: string; reviewItems: ReviewItem[]; outcomes: Record<string, string> | null }>([
        { case: 'with outcomes', reviewItems: [flowNodeItem([])], outcomes: {} },
        { case: 'without outcomes', reviewItems: [flowNodeItem([])], outcomes: null },
        { case: 'when only a model config names secrets', reviewItems: [modelConfigItem()], outcomes: null },
    ])(
        'shows no Secret card and no Secret section when the file declares no names: $case',
        ({ reviewItems, outcomes }) => {
            const { host } = render(
                reviewItems,
                { secretOutcomes: outcomes, createsMissingSecrets: true },
                previewOfFlowAndTool()
            );

            // The row of cards is shown, so a missing Secret card means there is none.
            expect(summaryCard(host, 'Flow')).toBeDefined();
            expect(summaryCard(host, 'Secret')).toBeUndefined();
            expect(host.querySelector('[data-test="review-secrets-section"]')).toBeNull();
            expect(summaryTotal(host)).toBe('2');
        }
    );

    it.each([
        { createsMissingSecrets: true, says: 'placeholder value' },
        { createsMissingSecrets: false, says: 'will not be bound' },
    ])(
        'without outcomes shows the names bare and one general note: creates missing secrets $createsMissingSecrets',
        ({ createsMissingSecrets, says }) => {
            const { host } = render([toolItem(['LIVE_KEY'])], { secretOutcomes: null, createsMissingSecrets });

            expect(secretsShown(host)).toBe('LIVE_KEY');
            const notes = host.querySelectorAll('[data-test="review-secrets-general-note"]');
            expect(notes).toHaveLength(1);
            expect(normalized(notes[0])).toContain(says);
        }
    );

    it.each<{ case: string; reviewItems: ReviewItem[]; outcomes: Record<string, string> | null }>([
        { case: 'without outcomes, for code that declares no secret', reviewItems: [flowNodeItem([])], outcomes: null },
        // A model config's secret names are no code the import binds.
        {
            case: 'without outcomes, when only a model config names secrets',
            reviewItems: [modelConfigItem()],
            outcomes: null,
        },
        { case: 'with outcomes', reviewItems: [flowNodeItem(['LIVE_KEY'])], outcomes: { LIVE_KEY: 'bound' } },
    ])('shows no general note $case', ({ reviewItems, outcomes }) => {
        const { host } = render(reviewItems, { secretOutcomes: outcomes, createsMissingSecrets: true });

        expect(host.querySelector('[data-test="review-secrets-general-note"]')).toBeNull();
    });

    it('warns once about the secrets the import will create, sorted and unique', () => {
        const { host } = render([toolItem(['ZETA_KEY']), toolItem(['ALPHA_KEY', 'ZETA_KEY', 'LIVE_KEY'])], {
            secretOutcomes: { ZETA_KEY: 'created', ALPHA_KEY: 'created', LIVE_KEY: 'bound' },
            createsMissingSecrets: true,
        });

        const warnings = host.querySelectorAll('[data-test="review-secrets-placeholder-warning"]');
        expect(warnings).toHaveLength(1);
        expect(normalized(warnings[0])).toContain('ALPHA_KEY, ZETA_KEY.');
        expect(normalized(warnings[0])).not.toContain('LIVE_KEY');
    });

    it('does not warn about placeholders when the import will create none', () => {
        const { host } = render([flowNodeItem(['LIVE_KEY', 'GONE_KEY'])], {
            secretOutcomes: { LIVE_KEY: 'bound', GONE_KEY: 'not_found' },
            createsMissingSecrets: false,
        });

        expect(host.querySelector('[data-test="review-secrets-placeholder-warning"]')).toBeNull();
    });
});
