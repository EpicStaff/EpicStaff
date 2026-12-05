import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, NO_ERRORS_SCHEMA, output } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ReactiveFormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';
import {
    ConfirmationDialogService,
    ConfirmationResult,
    CustomInputComponent,
    SelectComponent,
    WebhookLegacyUrlComponent,
} from '@shared/components';
import { ActionCode, NodeType, WebhookTriggerModel } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { TelegramTriggerNodeModel } from '../../../core/models/node.model';
import { TelegramTriggerNodeField, TelegramWebhookInfo } from '../../../core/models/telegram-trigger.model';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { SavedFlowStateService } from '../../../services/saved-flow-state.service';
import { TestPayloadTextCheck } from '../../../utils/test-run';
import {
    INVALID_TEST_PAYLOAD_NOT_SAVED_MESSAGE,
    TEST_PAYLOAD_SAVED_OTHER_CHANGES_NOT_SAVED_MESSAGE,
} from '../shared/test-payload-section/trigger-test-payload.state';
import { WebhookTriggerCardComponent } from '../shared/webhook-trigger-card/webhook-trigger-card.component';
import { TelegramTriggerNodePanelComponent } from './telegram-trigger-node-panel.component';
import { TelegramWebhookRegistrationComponent } from './telegram-webhook-registration/telegram-webhook-registration.component';

const MESSAGE_ID: TelegramTriggerNodeField = {
    id: 1,
    parent: 'message',
    field_name: 'message_id',
    variable_path: 'variables.id',
};
const MESSAGE_TEXT: TelegramTriggerNodeField = {
    id: 2,
    parent: 'message',
    field_name: 'text',
    variable_path: 'variables.text',
};
/** The example Telegram update for MESSAGE_ID, nested under its parent as the runtime update is. */
const MESSAGE_ID_SAMPLE = '{\n  "message": {\n    "message_id": 1\n  }\n}';
const SAVED_PAYLOAD = { message: { message_id: 9 } };
const SAVED_PAYLOAD_TEXT = '{\n  "message": {\n    "message_id": 9\n  }\n}';
const EDITED_PAYLOAD = { message: { message_id: 5 } };

function telegramNode(
    data: Partial<TelegramTriggerNodeModel['data']> = {},
    node: Partial<TelegramTriggerNodeModel> = {}
): TelegramTriggerNodeModel {
    return {
        id: 'telegram-1',
        backendId: 12,
        nodeUuid: 'node-uuid-telegram-1',
        type: NodeType.TELEGRAM_TRIGGER,
        node_name: 'Telegram Trigger #1',
        data: {
            telegram_bot_api_key_secret_id: 5,
            webhook_trigger: 3,
            fields: [MESSAGE_ID],
            test_payload: {},
            ...data,
        },
        position: { x: 0, y: 0 },
        ports: null,
        size: { width: 200, height: 100 },
        input_map: {},
        output_variable_path: null,
        ...node,
    };
}

/** Stands in for the registration check (its own spec covers it); the panel decides only what it is given. */
@Component({ selector: 'app-telegram-webhook-registration', template: '' })
class RegistrationStubComponent {
    readonly nodeId = input<string>();
    readonly backendId = input<number | null>(null);
    readonly botKeySecretId = input<number | null>(null);
    readonly hasUnsavedConnectionChanges = input<boolean>(false);
    readonly readonly = input<boolean>(false);
    readonly legacyUrl = input<string | null>(null);
}

/** Stands in for the payload editor (Monaco): what it is shown, and what the user types or presses in it. */
@Component({ selector: 'app-test-payload-section', template: '' })
class PayloadSectionStubComponent {
    readonly text = input<string>('');
    readonly readonly = input<boolean>(false);
    readonly check = input<TestPayloadTextCheck | null>(null);
    readonly serverErrors = input<readonly string[]>([]);
    readonly collapsible = input<boolean>(true);
    readonly fullHeight = input<boolean>(false);
    readonly allowExpand = input<boolean>(true);
    readonly actionLabel = input<string>('');
    readonly actionIcon = input<string | null>(null);
    readonly actionDisabledReason = input<string | null>(null);
    readonly textChange = output<string>();
    readonly action = output<void>();
    readonly expand = output<void>();
}

describe('TelegramTriggerNodePanelComponent', () => {
    let fixture: ComponentFixture<TelegramTriggerNodePanelComponent>;
    let toast: Record<string, ReturnType<typeof vi.fn>>;
    let confirm: ReturnType<typeof vi.fn>;
    let confirmResult: ConfirmationResult;
    let dialogResult: TelegramTriggerNodeField[] | undefined;

    beforeEach(() => {
        toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() };
        confirmResult = true;
        confirm = vi.fn(() => of(confirmResult));
        dialogResult = undefined;
    });

    interface Options {
        canUpdateFlows?: boolean;
        canRunFlows?: boolean;
        isPreview?: boolean;
    }

    /** The real panel template; its shared controls stay unrendered elements, the two children are stubs. */
    function configure({ canUpdateFlows = true, canRunFlows = true, isPreview = false }: Options = {}): void {
        const can = (_resource: unknown, action: ActionCode): boolean =>
            action === ActionCode.Use ? canRunFlows : canUpdateFlows;
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
                { provide: ToastService, useValue: toast },
                {
                    provide: PermissionsService,
                    useValue: { can, canAny: () => canUpdateFlows, isActivePermissionsLoaded: () => true },
                },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        getSecrets: () => of([]),
                        selectItems: () => [],
                        isBinned: () => false,
                        secrets: () => [],
                        maskTail: (tail: string) => tail,
                    },
                },
                { provide: Dialog, useValue: { open: () => ({ closed: of(dialogResult) }) } },
                { provide: ConfirmationDialogService, useValue: { confirm } },
            ],
        });
        TestBed.overrideComponent(TelegramTriggerNodePanelComponent, {
            set: {
                imports: [RegistrationStubComponent, PayloadSectionStubComponent, WebhookLegacyUrlComponent],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
    }

    function markSaved(...nodes: TelegramTriggerNodeModel[]): void {
        TestBed.inject(SavedFlowStateService).setSavedFlow({ nodes, connections: [] });
        fixture?.detectChanges();
    }

    function render(node: TelegramTriggerNodeModel): TelegramTriggerNodePanelComponent {
        fixture = TestBed.createComponent(TelegramTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    /** Opens a node whose canvas state equals its saved state, as right after loading the flow. */
    function openSaved(node: TelegramTriggerNodeModel, options: Options = {}): TelegramTriggerNodePanelComponent {
        configure(options);
        TestBed.inject(SavedFlowStateService).setSavedFlow({ nodes: [node], connections: [] });
        return render(node);
    }

    function registration(): RegistrationStubComponent | null {
        return fixture.debugElement.query(By.directive(RegistrationStubComponent))?.componentInstance ?? null;
    }

    function payloadSection(): PayloadSectionStubComponent {
        return fixture.debugElement.query(By.directive(PayloadSectionStubComponent)).componentInstance;
    }

    function typePayload(text: string): void {
        payloadSection().textChange.emit(text);
        fixture.detectChanges();
    }

    function pressInsertExample(): void {
        payloadSection().action.emit();
        fixture.detectChanges();
    }

    function editingButton(): HTMLElement | undefined {
        return Array.from<HTMLElement>(fixture.nativeElement.querySelectorAll('app-button')).find(
            (button) => button.textContent?.trim() === 'Editing'
        );
    }

    /** Picks the output fields in the Editing dialog. */
    function pickFields(fields: TelegramTriggerNodeField[]): void {
        dialogResult = fields;
        editingButton()!.click();
        fixture.detectChanges();
    }

    /** What the panel shell would render in its header from the panel's template. */
    function headerActionTags(): string[] {
        const view = fixture.componentInstance.headerActionsTemplate()!.createEmbeddedView({});
        view.detectChanges();
        return view.rootNodes
            .filter((rootNode): rootNode is Element => rootNode instanceof Element)
            .map((element) => element.tagName.toLowerCase());
    }

    function setFormValue(panel: TelegramTriggerNodePanelComponent, control: string, value: unknown): void {
        panel.form.get(control)!.setValue(value);
        fixture.detectChanges();
    }

    // The registration check reads the backend's saved node, so it gets the saved values, not the form's.
    describe('Telegram registration check', () => {
        it.each<[string, TelegramTriggerNodeModel, string, unknown, boolean]>([
            ['a different bot key', telegramNode(), 'telegram_bot_api_key_secret_id', 6, true],
            ['a different webhook trigger', telegramNode(), 'webhook_trigger', 4, true],
            ['a new node name', telegramNode(), 'node_name', 'Renamed trigger', false],
            [
                'the id of the loaded nested trigger object',
                telegramNode({ webhook_trigger: { id: 3, path: 'bot' } as never }),
                'webhook_trigger',
                3,
                false,
            ],
        ])('after picking %s, says whether the connection has unsaved changes', (_, node, control, value, flagged) => {
            const panel = openSaved(node);

            setFormValue(panel, control, value);

            expect(registration()!.hasUnsavedConnectionChanges()).toBe(flagged);
        });

        it('gives a never-saved node nothing to check or compare against', () => {
            configure();
            const panel = render(telegramNode({}, { backendId: null }));

            setFormValue(panel, 'telegram_bot_api_key_secret_id', 6);

            expect(registration()!.backendId()).toBeNull();
            expect(registration()!.botKeySecretId()).toBeNull();
            expect(registration()!.hasUnsavedConnectionChanges()).toBe(false);
        });

        // Switching panels autosaves the form into the canvas node without calling the backend, so the
        // canvas node carries the new key while the backend (and Telegram) still has the old one.
        it('keeps checking the saved bot key after an autosave on panel switch, and flags the new one on reopening', () => {
            const first = openSaved(telegramNode({ telegram_bot_api_key_secret_id: 5 }));
            setFormValue(first, 'telegram_bot_api_key_secret_id', 6);
            const autosavedNode = first.onSave()!;
            fixture.destroy();

            const reopened = render(autosavedNode);

            expect(reopened.form.get('telegram_bot_api_key_secret_id')!.value).toBe(6);
            expect(registration()!.botKeySecretId()).toBe(5);
            expect(registration()!.hasUnsavedConnectionChanges()).toBe(true);
        });

        it('checks the new bot key once it is saved to the backend', () => {
            const panel = openSaved(telegramNode({ telegram_bot_api_key_secret_id: 5 }));
            setFormValue(panel, 'telegram_bot_api_key_secret_id', 6);

            markSaved(panel.onSave()!);

            expect(registration()!.botKeySecretId()).toBe(6);
            expect(registration()!.hasUnsavedConnectionChanges()).toBe(false);
        });

        // A preview's saved state is never written, and the live registration says nothing about an old version.
        it.each([
            ['shown in the live editor', false, true],
            ['hidden in a version preview', true, false],
        ])('is %s', (_, isPreview, shown) => {
            openSaved(telegramNode(), { isPreview });

            expect(registration() !== null).toBe(shown);
        });
    });

    describe('permissions', () => {
        it('offers editing, Register and a test run to a user who may update and run flows', () => {
            const panel = openSaved(telegramNode());

            expect(panel.form.enabled).toBe(true);
            expect(editingButton()).toBeDefined();
            expect(registration()!.readonly()).toBe(false);
            expect(payloadSection().readonly()).toBe(false);
            expect(headerActionTags()).toContain('app-run-test-payload-button');
        });

        it.each([
            ['without Flows:Update', false, true],
            ['without Flows:Use', true, false],
        ])(
            'is read-only %s: no field editing, no Register, no test run, nothing saved',
            (_, canUpdateFlows, canRunFlows) => {
                const panel = openSaved(telegramNode(), { canUpdateFlows, canRunFlows });

                expect(panel.form.disabled).toBe(true);
                expect(editingButton()).toBeUndefined();
                expect(registration()!.readonly()).toBe(true);
                expect(payloadSection().readonly()).toBe(true);
                expect(headerActionTags()).not.toContain('app-run-test-payload-button');
                expect(panel.onSave()).toBeNull();
            }
        );
    });

    describe('test payload', () => {
        it('never saves an unedited sample', () => {
            const panel = openSaved(telegramNode());

            expect(panel.isDirty()).toBe(false);
            expect(panel.onSaveSilently()!.data.test_payload).toEqual({});
        });

        it('keeps a saved payload instead of the sample', () => {
            const panel = openSaved(telegramNode({ test_payload: SAVED_PAYLOAD }));

            expect(panel.onSaveSilently()!.data.test_payload).toEqual(SAVED_PAYLOAD);
        });

        it('saves an edited sample', () => {
            const panel = openSaved(telegramNode());

            typePayload('{"message": {"message_id": 5}}');

            expect(panel.onSaveSilently()!.data.test_payload).toEqual(EDITED_PAYLOAD);
        });

        it('leaves an unedited sample unsaved when the picked fields change', () => {
            const panel = openSaved(telegramNode());

            pickFields([MESSAGE_ID, MESSAGE_TEXT]);

            expect(panel.onSaveSilently()!.data.test_payload).toEqual({});
        });

        it('keeps an edited payload when the picked fields change', () => {
            openSaved(telegramNode());
            typePayload('{"message": {}}');

            pickFields([MESSAGE_ID, MESSAGE_TEXT]);

            expect(payloadSection().text()).toBe('{"message": {}}');
        });

        it.each<[string, (panel: TelegramTriggerNodePanelComponent) => TelegramTriggerNodeModel | null]>([
            ['closing the panel', (panel) => panel.onSave()],
            ['Ctrl+S', (panel) => panel.onSaveSilently()],
        ])('on %s with an invalid payload edit: saves the rest, keeps the saved payload and says so', (_, save) => {
            const panel = openSaved(telegramNode({ test_payload: SAVED_PAYLOAD }));
            setFormValue(panel, 'node_name', 'Renamed');
            typePayload('{"message": ');

            const savedNode = save(panel);

            expect(savedNode!.node_name).toBe('Renamed');
            expect(savedNode!.data.test_payload).toEqual(SAVED_PAYLOAD);
            expect(toast['warning']).toHaveBeenCalledExactlyOnceWith(INVALID_TEST_PAYLOAD_NOT_SAVED_MESSAGE);
            expect(panel.isDirty()).toBe(true);
        });

        describe('while the form is invalid (no bot key)', () => {
            function openWithoutBotKey(): TelegramTriggerNodePanelComponent {
                const panel = openSaved(
                    telegramNode({ telegram_bot_api_key_secret_id: null, test_payload: SAVED_PAYLOAD })
                );
                expect(panel.form.invalid).toBe(true);
                return panel;
            }

            it('closing the panel saves a valid payload edit alone onto the last saved node', () => {
                const panel = openWithoutBotKey();
                const lastSavedNode = panel.node();
                setFormValue(panel, 'node_name', 'Renamed');
                typePayload(JSON.stringify(EDITED_PAYLOAD));

                const savedNode = panel.onSave();

                expect(savedNode).toEqual({
                    ...lastSavedNode,
                    data: { ...lastSavedNode.data, test_payload: EDITED_PAYLOAD },
                });
                expect(toast['warning']).toHaveBeenCalledExactlyOnceWith(
                    TEST_PAYLOAD_SAVED_OTHER_CHANGES_NOT_SAVED_MESSAGE
                );
                // The rename is still unsaved; the payload is not saved again.
                expect(panel.isDirty()).toBe(true);
                expect(panel.onSave()).toBeNull();
                expect(toast['warning']).toHaveBeenCalledTimes(1);
            });

            it('Ctrl+S saves nothing and leaves every edit as it was', () => {
                const panel = openWithoutBotKey();
                setFormValue(panel, 'node_name', 'Renamed');
                typePayload(JSON.stringify(EDITED_PAYLOAD));

                expect(panel.onSaveSilently()).toBeNull();

                expect(toast['warning']).not.toHaveBeenCalled();
                expect(panel.form.value.node_name).toBe('Renamed');
                expect(payloadSection().text()).toBe(JSON.stringify(EDITED_PAYLOAD));
                // The payload edit is still unsaved: closing the panel saves it.
                expect(panel.onSave()!.data.test_payload).toEqual(EDITED_PAYLOAD);
            });

            it('saves a payload edit that breaks a field rule, as a full save does', () => {
                const panel = openWithoutBotKey();
                typePayload('{"callback_query": {}}');
                expect(payloadSection().check()!.ruleErrors).not.toEqual([]);

                expect(panel.onSave()!.data.test_payload).toEqual({ callback_query: {} });
            });

            it.each<[string, (() => void) | null]>([
                ['payload text that is not valid JSON', () => typePayload('{"message": ')],
                ['an unedited payload', null],
            ])('saves nothing for %s', (_, edit) => {
                const panel = openWithoutBotKey();
                setFormValue(panel, 'node_name', 'Renamed');
                edit?.();

                expect(panel.onSave()).toBeNull();
                expect(panel.onSaveSilently()).toBeNull();
                expect(toast['warning']).not.toHaveBeenCalled();
                expect(panel.isDirty()).toBe(true);
            });

            it('saves the whole node once the bot key is picked', () => {
                const panel = openWithoutBotKey();
                typePayload(JSON.stringify(EDITED_PAYLOAD));
                panel.onSave();

                setFormValue(panel, 'telegram_bot_api_key_secret_id', 7);
                const savedNode = panel.onSave();

                expect(savedNode!.data.telegram_bot_api_key_secret_id).toBe(7);
                expect(savedNode!.data.test_payload).toEqual(EDITED_PAYLOAD);
                expect(panel.isDirty()).toBe(false);
            });
        });

        describe('Insert example', () => {
            it.each<[string, (() => void) | null]>([
                ['the unedited sample', null],
                ['an empty payload', () => typePayload('{}')],
            ])('replaces %s without asking, as an edit that is saved', (_, edit) => {
                const panel = openSaved(telegramNode());
                edit?.();

                pressInsertExample();

                expect(confirm).not.toHaveBeenCalled();
                expect(payloadSection().text()).toBe(MESSAGE_ID_SAMPLE);
                expect(panel.isDirty()).toBe(true);
                expect(panel.onSaveSilently()!.data.test_payload).toEqual({ message: { message_id: 1 } });
            });

            it('asks before replacing a saved payload and replaces it on yes', () => {
                openSaved(telegramNode({ test_payload: SAVED_PAYLOAD }));
                confirmResult = true;

                pressInsertExample();

                expect(confirm).toHaveBeenCalledTimes(1);
                expect(payloadSection().text()).toBe(MESSAGE_ID_SAMPLE);
            });

            it('keeps an edited payload when the replacement is declined or the dialog is closed', () => {
                openSaved(telegramNode());
                typePayload('{"message": ');

                confirmResult = false;
                pressInsertExample();
                confirmResult = 'close';
                pressInsertExample();

                expect(confirm).toHaveBeenCalledTimes(2);
                expect(payloadSection().text()).toBe('{"message": ');
            });

            it('does nothing in read-only mode', () => {
                openSaved(telegramNode({ test_payload: SAVED_PAYLOAD }), { canUpdateFlows: false });

                pressInsertExample();

                expect(confirm).not.toHaveBeenCalled();
                expect(payloadSection().text()).toBe(SAVED_PAYLOAD_TEXT);
            });
        });
    });
});

// jsdom has no ResizeObserver; the overflow directive behind <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

// What the switch does and when it is refused is the trigger card's (webhook-trigger-card.component.spec.ts); the panel
// adds the registration check, which a switch changes.
describe('TelegramTriggerNodePanelComponent Online switch of the picked trigger and the registration check', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const TRIGGER_URL = '/api/webhook-triggers/3/';
    const WEBHOOK_INFO_URL = '/api/telegram-trigger-nodes/12/webhook-info/';
    const LIVE_URL = 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/tgew';
    const ONLINE: WebhookTriggerModel = {
        id: 3,
        path: 'tgew',
        live_url: LIVE_URL,
        auth: { kind: 'telegram', secret_tail: 'a1b2', secret_id: 4 },
        is_enabled: true,
    };
    const OFFLINE: WebhookTriggerModel = { ...ONLINE, is_enabled: false };
    const REGISTERED: TelegramWebhookInfo = {
        registered_url: `${LIVE_URL}/`,
        expected_url: `${LIVE_URL}/`,
        is_match: true,
        pending_update_count: 0,
        last_error_message: null,
        last_error_date: null,
        registration_blocker: null,
    };
    const BLOCKED_OFFLINE: TelegramWebhookInfo = {
        ...REGISTERED,
        registration_blocker: { code: 'webhook_trigger_offline', message: 'The webhook trigger is offline.' },
    };

    let fixture: ComponentFixture<TelegramTriggerNodePanelComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;

    /** Opens the saved node with the trigger it links and the registration Telegram reports for it. */
    function open(trigger: WebhookTriggerModel, info: TelegramWebhookInfo): void {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                {
                    provide: ToastService,
                    useValue: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
                },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, isActivePermissionsLoaded: () => true },
                },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        getSecrets: () => of([]),
                        selectItems: () => [],
                        isBinned: () => false,
                        secrets: () => [],
                        maskTail: (tail: string) => tail,
                    },
                },
            ],
        });
        // The trigger card and the registration check are real; the rest stays unrendered.
        TestBed.overrideComponent(TelegramTriggerNodePanelComponent, {
            set: {
                imports: [
                    ReactiveFormsModule,
                    CustomInputComponent,
                    SelectComponent,
                    WebhookTriggerCardComponent,
                    TelegramWebhookRegistrationComponent,
                    WebhookLegacyUrlComponent,
                ],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        const node = telegramNode({ fields: [] });
        TestBed.inject(SavedFlowStateService).setSavedFlow({ nodes: [node], connections: [] });
        fixture = TestBed.createComponent(TelegramTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [trigger] });
        httpMock.expectOne(WEBHOOK_INFO_URL).flush(info);
        fixture.detectChanges();
    }

    afterEach(() => {
        fixture.destroy();
        vi.unstubAllGlobals();
        httpMock.verify();
    });

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function onlineSwitch(): HTMLInputElement {
        return host().querySelector<HTMLInputElement>('input[aria-label="tgew online"]')!;
    }

    function press(): void {
        onlineSwitch().click();
        fixture.detectChanges();
    }

    function blockerText(): string | null {
        const blocker = host().querySelector('.telegram-registration__blocker');
        return blocker ? (blocker.textContent ?? '').replace(/\s+/g, ' ').trim() : null;
    }

    it('checks the registration again once the trigger is taken offline, which then blocks it', () => {
        open(ONLINE, REGISTERED);

        press();
        overlay.querySelector<HTMLButtonElement>('.confirm-button')!.click();
        fixture.detectChanges();
        httpMock.expectOne(TRIGGER_URL).flush(OFFLINE);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [OFFLINE] });
        httpMock.expectOne(WEBHOOK_INFO_URL).flush(BLOCKED_OFFLINE);
        fixture.detectChanges();

        expect(onlineSwitch().checked).toBe(false);
        expect(blockerText()).not.toBeNull();
    });

    it('checks the registration again once the trigger is back online, which clears the block without changing the flow', () => {
        open(OFFLINE, BLOCKED_OFFLINE);
        expect(blockerText()).not.toBeNull();

        press();
        httpMock.expectOne(TRIGGER_URL).flush(ONLINE);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [ONLINE] });
        httpMock.expectOne(WEBHOOK_INFO_URL).flush(REGISTERED);
        fixture.detectChanges();

        expect(onlineSwitch().checked).toBe(true);
        expect(blockerText()).toBeNull();
        expect(host().querySelector('.telegram-registration__registered-url')?.textContent).toContain(LIVE_URL);
        expect(fixture.componentInstance.isDirty()).toBe(false);
        expect(fixture.componentInstance.form.value.webhook_trigger).toBe(3);
    });
});

describe('TelegramTriggerNodePanelComponent with a bot key the user cannot see', () => {
    // The backend reads a secret the user can't see as null and names it in `reference_names`; null keeps it.
    const HIDDEN_KEY_NODE = registrationNode(
        { telegram_bot_api_key_secret_id: null },
        { referenceNames: { telegram_bot_api_key_secret_id: 'Support bot key' } }
    );

    /** As `openSaved`, for a user who may edit and run the flow. */
    function openEditable(node: TelegramTriggerNodeModel): Panel {
        configure();
        TestBed.overrideProvider(PermissionsService, { useValue: { can: () => true } });
        markSaved(node);
        return open(node);
    }

    it('shows the key by name, accepts the form without picking another, and keeps it on save', () => {
        const { panel } = openEditable(HIDDEN_KEY_NODE);

        expect(panel['hiddenBotKey']()).toEqual({ name: 'Support bot key', kind: 'secret' });
        expect(panel.form.valid).toBe(true);
        expect(panel.onSave()!.data.telegram_bot_api_key_secret_id).toBeNull();
    });

    it('cannot be replaced: the key is locked, so the picker offers no change and null keeps the hidden one', () => {
        const { panel } = openEditable(HIDDEN_KEY_NODE);

        expect(panel.form.get('telegram_bot_api_key_secret_id')!.disabled).toBe(true);
        expect(panel.onSave()!.data.telegram_bot_api_key_secret_id).toBeNull();
    });

    it('requires a key on a node that holds none', () => {
        const { panel } = openEditable(registrationNode({ telegram_bot_api_key_secret_id: null }));

        expect(panel['hiddenBotKey']()).toBeNull();
        expect(panel.form.get('telegram_bot_api_key_secret_id')!.hasError('required')).toBe(true);
    });
});
