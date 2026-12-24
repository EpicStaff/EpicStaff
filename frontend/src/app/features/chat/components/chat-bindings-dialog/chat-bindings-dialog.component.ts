import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { DOCUMENT, formatNumber, NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    afterNextRender,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    Injector,
    LOCALE_ID,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import {
    AbstractControl,
    FormControl,
    FormGroup,
    ReactiveFormsModule,
    ValidationErrors,
    ValidatorFn,
    Validators,
} from '@angular/forms';
import {
    AllowedSendersFieldComponent,
    AllowedSendersHints,
    ButtonComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    CopyFieldComponent,
    CustomInputComponent,
    DialogShellComponent,
    HintMessageComponent,
    InputNumberComponent,
    RadioButtonComponent,
    SelectComponent,
    SelectItem,
    StringListComponent,
    TabButtonComponent,
    TextareaComponent,
    ToggleSwitchComponent,
    TooltipComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { notWhitespaceValidator } from '@shared/form-validators';
import { ActionCode, ALLOWED_SOURCE_ENTRIES_MAX, ApiErrorDetail, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import {
    AllowedSenderEntryRules,
    displayedSenderEntry,
    escapeHtml,
    extractApiErrors,
    extractErrorCode,
    extractHttpErrorMessage,
    extractServerMessage,
    isFocusWithinOrLost,
} from '@shared/utils';
import { catchError, EMPTY, filter, map, merge, Observable, of, switchMap, tap } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { FlowsApiService } from '../../../flows/services/flows-api.service';
import {
    CHAT_ALLOWED_ORIGINS_MAX,
    CHAT_BINDING_DEFAULTS,
    CHAT_BOT_DISPLAY_NAME_DEFAULT,
    ChatBinding,
    ChatBindingInput,
    ChatBindingLimits,
    ChatBindingWithSecret,
    ChatBotKey,
    ChatBotSourceMode,
    ChatBudgetExhaustedBehaviour,
    ChatContractMissing,
    ChatConversationStyle,
    ChatIdentityMode,
    ChatResponseTimeoutAction,
} from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';
import { allowedOriginError, normalizeOrigin } from '../../utils/allowed-origin.util';
import { bindingPatch } from '../../utils/binding-patch.util';
import { hasContractGaps } from '../../utils/contract-fix.util';
import { normalizePublicName, publicNameError, validationReason } from '../../utils/public-name.util';
import { ChatContractFixComponent } from '../chat-contract-fix/chat-contract-fix.component';
import { ChatTelegramConnectionComponent } from '../chat-telegram-connection/chat-telegram-connection.component';

const IDENTITY_ITEMS: SelectItem<ChatIdentityMode>[] = [
    { name: 'Anonymous visitors', value: 'anonymous' },
    { name: 'Signed identity token from your backend', value: 'signed' },
];
const ON_EXHAUSTED_ITEMS: SelectItem<ChatBudgetExhaustedBehaviour>[] = [
    { name: 'Reply with a fixed message', value: 'reply' },
    { name: 'Hand off to an operator', value: 'handoff' },
];
const ON_RESPONSE_TIMEOUT_ITEMS: SelectItem<ChatResponseTimeoutAction>[] = [
    { name: 'Hand back to the bot', value: 'handback' },
    { name: 'Mark as overdue', value: 'overdue' },
    { name: 'Keep waiting', value: 'wait' },
];
const STYLE_OPTIONS: { value: ChatConversationStyle; label: string; description: string }[] = [
    {
        value: 'support',
        label: 'Support',
        description: 'Each conversation closes once resolved or quiet; the bot starts fresh in the next one.',
    },
    {
        value: 'ongoing',
        label: 'Ongoing',
        description: 'One long-lived conversation per visitor that never closes by itself; the bot keeps the context.',
    },
];

type BudgetField = 'token_budget_per_conversation' | 'daily_token_budget';
const BUDGET_FIELDS: BudgetField[] = ['token_budget_per_conversation', 'daily_token_budget'];
const BUDGET_DESCRIPTIONS: Record<BudgetField, string> = {
    token_budget_per_conversation:
        'Once one conversation uses this many tokens in a UTC day, the bot stops answering it until the next day. ' +
        'See "When the budget is exhausted".',
    daily_token_budget:
        'Across every conversation of this desk, per UTC day. Shared by all visitors, so keep the ' +
        'per-conversation budget much lower: otherwise a few conversations from one visitor use it up for everyone.',
};

// The inactivity durations are typed in whole minutes or hours; the server stores seconds.
type DurationField = 'response_time_seconds' | 'close_after_seconds';
type DurationControl = 'response_time_minutes' | 'close_after_hours';
interface DurationUnit {
    control: DurationControl;
    seconds: number;
    // "at most 1,440 minutes", "longer than 1 minute".
    name: string;
    singularName: string;
    description: string;
}
const DURATION_FIELDS: DurationField[] = ['response_time_seconds', 'close_after_seconds'];
const DURATION_UNITS: Record<DurationField, DurationUnit> = {
    response_time_seconds: {
        control: 'response_time_minutes',
        seconds: 60,
        name: 'minutes',
        singularName: 'minute',
        description: 'How long a visitor may wait for a person before the action below.',
    },
    close_after_seconds: {
        control: 'close_after_hours',
        seconds: 3600,
        name: 'hours',
        singularName: 'hour',
        description: 'A Support conversation closes after this long without a message.',
    },
};
// The number fields checked against a deployment cap.
const CAPPED_CONTROLS: (BudgetField | DurationControl)[] = [
    ...BUDGET_FIELDS,
    ...DURATION_FIELDS.map((field) => DURATION_UNITS[field].control),
];

type TextField = 'name' | 'bot_display_name' | 'operator_display_name' | 'delivery_url';
const TEXT_FIELD_LABELS: Record<TextField, string> = {
    name: 'Name',
    bot_display_name: 'Displayed bot name',
    operator_display_name: 'Displayed operator name',
    delivery_url: 'Delivery URL',
};
const TEXT_FIELDS = Object.keys(TEXT_FIELD_LABELS) as TextField[];
// A server refusal the dialog shows on a field: a text field's, or the allowed senders' (either of their two fields).
type RefusedField = TextField | 'senders';
const REFUSED_FIELD_LABELS: Record<RefusedField, string> = { ...TEXT_FIELD_LABELS, senders: 'Allowed senders' };

// The bot API's allowed senders read as the webhook trigger's, without presets (the server refuses them here).
const BOT_SENDER_RULES: AllowedSenderEntryRules = { anyOptionLabel: 'Any address', allowsPresets: false };
const BOT_SENDER_HINTS: AllowedSendersHints = {
    any: 'The bot key is the only check.',
    list: 'Calls from other addresses get 403. The bot key is still required.',
};
const EMPTY_SENDER_LIST_MESSAGE = 'Add at least one address or range.';
// The server names the allowed senders by either of their fields; its refusal of either shows on the setting.
const SENDER_FIELDS: readonly string[] = ['bot_source_mode', 'bot_allowed_source_cidrs'];

const DEFAULTS_MISSING_MESSAGE = "Couldn't fill in this desk's default settings. Close the dialog and try again.";
const PAUSED_ON_SAVE_MESSAGE = 'Saved but paused: the flow does not meet the chat contract.';

/** What a checked flow lacks for the chat contract; `gaps` is null when it lacks nothing (or was not found). */
interface CheckedContract {
    errors: string[];
    gaps: { graphId: number; missing: ChatContractMissing } | null;
}
const NO_CONTRACT_CHECK: CheckedContract = { errors: [], gaps: null };

let nextDialogId = 0;

/**
 * How the desk talks to a messenger, picked on the Integration tab: its built-in Telegram bot, or the bridge (the bot
 * API: your bot calls the messages endpoint with the bot key and gets pushes at the delivery URL). A desk uses one.
 */
type IntegrationMode = 'telegram' | 'bridge';
const INTEGRATION_MODE_OPTIONS: { value: IntegrationMode; label: string }[] = [
    { value: 'telegram', label: 'Telegram' },
    { value: 'bridge', label: 'Bridge' },
];
const TURN_OFF_BOT_API_CONFIRMATION: ConfirmationDialogData = {
    title: 'Turn off bot API?',
    message: "Your bot's calls will be refused.",
    confirmText: 'Turn off',
    cancelText: 'Cancel',
    type: 'danger',
};
const SWITCH_TO_TELEGRAM_CONFIRMATION: ConfirmationDialogData = {
    title: 'Switch to Telegram?',
    message: "Remove the bot key? The bridge stops receiving messages, and your bot's calls are refused.",
    confirmText: 'Remove key',
    cancelText: 'Cancel',
    type: 'danger',
};

/**
 * The fields each action outside Save changes, and the only ones it updates in the dialog's copy of the desk: Save sends
 * what the form changed against what it was filled from, so taking any other field of the server's fresh copy would
 * send another admin's newer value back as this form's older one.
 */
const TELEGRAM_FIELDS = ['telegram', 'delivery_failing_since', 'delivery_last_error', 'updated_at'] as const;
const PUBLIC_KEY_FIELDS = ['public_key', 'updated_at'] as const;
type SideActionField = (typeof TELEGRAM_FIELDS)[number] | (typeof PUBLIC_KEY_FIELDS)[number] | 'bot_api_enabled';
type SideActionChanges = Partial<Pick<ChatBinding, SideActionField>>;

/** The mode a desk's settings open in: the one in use, else the bridge once anything of it is set, else Telegram. */
function initialIntegrationMode(binding: ChatBinding | null): IntegrationMode {
    if (!binding || binding.telegram) return 'telegram';
    return binding.bot_api_enabled || binding.delivery_url ? 'bridge' : 'telegram';
}

type BindingTab = 'general' | 'limits' | 'handoff' | 'inactivity' | 'integration';
type BindingControl = keyof ChatBindingsDialogComponent['form']['controls'];
const BRIDGE_CONTROLS: BindingControl[] = ['delivery_url', 'bot_source_mode', 'bot_allowed_source_cidrs'];
const BINDING_TABS: { id: BindingTab; label: string; controls: BindingControl[] }[] = [
    {
        id: 'general',
        label: 'General',
        controls: ['name', 'bot_display_name', 'graph_id', 'style', 'allowed_origins', 'identity_mode'],
    },
    {
        id: 'limits',
        label: 'Limits',
        controls: [
            'history_window',
            'max_message_length',
            'max_turns',
            'messages_per_minute',
            'token_budget_per_conversation',
            'daily_token_budget',
            'on_budget_exhausted',
            'budget_exhausted_message',
        ],
    },
    { id: 'handoff', label: 'Handoff', controls: ['handoff_enabled', 'operator_display_name'] },
    {
        id: 'inactivity',
        label: 'Inactivity',
        controls: ['response_time_minutes', 'on_response_timeout', 'handback_message', 'close_after_hours'],
    },
    // The bridge's settings; Telegram is saved by its own buttons, not by Save, so it has no form control.
    { id: 'integration', label: 'Integration', controls: BRIDGE_CONTROLS },
];

/** No binding = create mode; a binding = its settings. */
export interface ChatBindingsDialogData {
    binding: ChatBinding | null;
}

/**
 * Creates a chat binding or edits one's settings. Closes with the binding as it last saved it (without the identity
 * secret), or without a result when it saved nothing; ✕, Escape and a backdrop click close the same way. An
 * identity secret the server issues on save, and a bot key created here, are shown once before the dialog closes.
 */
@Component({
    selector: 'app-chat-bindings-dialog',
    imports: [
        NgTemplateOutlet,
        ReactiveFormsModule,
        AllowedSendersFieldComponent,
        ButtonComponent,
        ChatContractFixComponent,
        ChatTelegramConnectionComponent,
        CopyFieldComponent,
        CustomInputComponent,
        DialogShellComponent,
        HintMessageComponent,
        InputNumberComponent,
        RadioButtonComponent,
        SelectComponent,
        StringListComponent,
        TabButtonComponent,
        TextareaComponent,
        ToggleSwitchComponent,
        TooltipComponent,
        UserDatePipe,
        ValidationErrorsComponent,
    ],
    templateUrl: './chat-bindings-dialog.component.html',
    styleUrls: ['./chat-bindings-dialog.component.scss'],
})
export class ChatBindingsDialogComponent {
    // The bot key's part of the bridge, and where the focus goes after a key action there.
    private readonly botKeySection = viewChild<ElementRef<HTMLElement>>('botKeySection');
    private readonly botKeyCopyField = viewChild<CopyFieldComponent>('botKeyCopyField');
    private readonly createBotKeyButton = viewChild<ButtonComponent>('createBotKeyButton');
    // The Integration tab, and the first control of each of its modes: the focus goes there after a confirmed switch.
    private readonly integrationTab = viewChild<ElementRef<HTMLElement>>('integrationTab');
    private readonly messagesEndpointField = viewChild<CopyFieldComponent>('messagesEndpointField');
    private readonly telegramConnection = viewChild(ChatTelegramConnectionComponent);
    private readonly integrationModeSwitch = viewChild<RadioButtonComponent>('integrationModeSwitch');

    /**
     * The desk as the form was filled from: Save sends what the form changed against it. An action outside Save (a key,
     * Telegram) updates only the fields it changes (`applySideChanges`).
     */
    readonly binding = signal<ChatBinding | null>(
        inject<ChatBindingsDialogData | null>(DIALOG_DATA, { optional: true })?.binding ?? null
    );
    readonly isSubmitting = signal(false);
    // A new desk and its settings both open on General, the first tab: the desk's name and flow.
    readonly activeTab = signal<BindingTab>('general');
    readonly errorMessage = signal<string | null>(null);
    /** The server's refusals of named fields, said once for screen readers; each also shows under its field. */
    readonly fieldRefusalAnnouncement = signal('');
    readonly contractErrors = signal<string[]>([]);
    readonly contractGaps = signal<CheckedContract['gaps']>(null);
    /** The identity secret the last save issued; shown once instead of the form, gone when the dialog closes. */
    readonly revealedSecret = signal<string | null>(null);
    /** The bot key the last create or rotate issued; shown once in the bridge, gone when the dialog closes. */
    readonly revealedBotKey = signal<string | null>(null);
    /**
     * While a bot key is being created, rotated or removed: its buttons wait, and so do Save and closing the dialog, so
     * it never closes before a new key, the old one already refused, is shown.
     */
    readonly isChangingBotKey = signal(false);
    /** While the public key is being rotated (after its confirm): Save and closing wait, so the new key is shown. */
    readonly isRotatingPublicKey = signal(false);
    /**
     * While the Telegram tab's Connect, Disconnect or Register is under way: closing waits, so its answer is not
     * dropped.
     */
    private readonly isTelegramBusy = computed(() => this.telegramConnection()?.isBusy() ?? false);
    /**
     * A change outside Save (the public key, a bot key, Telegram) is under way: Save and closing the dialog wait for its
     * answer, which the desk shown and the opener must get.
     */
    readonly isChangingOutsideSave = computed(
        () => this.isRotatingPublicKey() || this.isChangingBotKey() || this.isTelegramBusy()
    );
    /** The Integration tab's mode shown; it changes once the other mode, if in use, is turned off. */
    readonly integrationMode = signal<IntegrationMode>(initialIntegrationMode(this.binding()));
    /**
     * Set by a save that leaves a key to show once (the identity secret it issued, a bot key created here): the form
     * gives way to the keys and Done, so the dialog never closes over a key the user may not have stored yet.
     */
    readonly showsIssuedKeys = signal(false);
    /** The server's refusal of the allowed senders, said under them until they are edited. */
    private readonly botSenderRefusal = signal<string | null>(null);
    /** What this dialog last saved (without the identity secret), handed to the opener on close; null when none. */
    protected readonly saved = signal<ChatBinding | null>(null);
    readonly flowItems = toSignal(
        inject(FlowsApiService)
            .getGraphsLight()
            .pipe(map((graphs) => graphs.map((graph): SelectItem<number> => ({ name: graph.name, value: graph.id })))),
        { initialValue: [] }
    );
    readonly isCreating = computed(() => this.binding() === null);
    readonly formTitle = computed(() => (this.isCreating() ? 'Create desk' : 'Desk settings'));
    readonly budgetTooltips = computed((): Record<BudgetField, string> => {
        const limits = this.limits();
        const describe = (field: BudgetField): string =>
            limits
                ? `${BUDGET_DESCRIPTIONS[field]} Default ${formatNumber(limits.defaults[field], this.locale)}, ` +
                  `at most ${formatNumber(limits.caps[field], this.locale)} on this deployment.`
                : BUDGET_DESCRIPTIONS[field];
        return {
            token_budget_per_conversation: describe('token_budget_per_conversation'),
            daily_token_budget: describe('daily_token_budget'),
        };
    });
    readonly budgetCaps = computed((): Record<BudgetField, number | null> => {
        const caps = this.limits()?.caps;
        return {
            token_budget_per_conversation: caps?.token_budget_per_conversation ?? null,
            daily_token_budget: caps?.daily_token_budget ?? null,
        };
    });
    /** The inactivity durations' default and cap, in the unit each is typed in. */
    readonly durationTooltips = computed((): Record<DurationField, string> => {
        const limits = this.limits();
        const describe = (field: DurationField): string => {
            const { description, seconds } = DURATION_UNITS[field];
            if (!limits) return description;
            const defaultUnits = toUnits(limits.defaults[field], seconds);
            const capUnits = Math.floor(limits.caps[field] / seconds);
            return (
                `${description} Default ${formatNumber(defaultUnits, this.locale)}, ` +
                `at most ${formatNumber(capUnits, this.locale)} on this deployment.`
            );
        };
        return {
            response_time_seconds: describe('response_time_seconds'),
            close_after_seconds: describe('close_after_seconds'),
        };
    });
    readonly durationCaps = computed((): Record<DurationField, number | null> => {
        const caps = this.limits()?.caps;
        const inUnits = (field: DurationField): number | null =>
            caps ? Math.floor(caps[field] / DURATION_UNITS[field].seconds) : null;
        return {
            response_time_seconds: inUnits('response_time_seconds'),
            close_after_seconds: inUnits('close_after_seconds'),
        };
    });

    readonly canUpdate = computed(() => this.permissionsService.can(ResourceCode.Chats, ActionCode.Update));

    // Creating shows General alone (with no tab row): the rest starts from the server's defaults. The settings show
    // every tab, General first.
    protected readonly tabs = computed(() =>
        this.isCreating() ? BINDING_TABS.filter(({ id }) => id === 'general') : BINDING_TABS
    );
    protected readonly identityItems = IDENTITY_ITEMS;
    protected readonly onExhaustedItems = ON_EXHAUSTED_ITEMS;
    protected readonly onResponseTimeoutItems = ON_RESPONSE_TIMEOUT_ITEMS;
    protected readonly styleOptions = STYLE_OPTIONS;
    // Allowed origins: one per row, a pasted or typed list split at commas and whitespace (an origin has neither).
    protected readonly originSeparators = /[\s,]+/;
    // An origin the desk already had passes as it is: it was saved before origins were checked, and refusing it would
    // block every other change to the desk. Only a new or edited origin is checked.
    protected readonly originError = (value: string): string | null =>
        this.savedOrigins.has(normalizeOrigin(value)) ? null : allowedOriginError(value);
    protected readonly originsMax = CHAT_ALLOWED_ORIGINS_MAX;
    protected readonly originsMaxText = `Up to ${CHAT_ALLOWED_ORIGINS_MAX} origins`;
    protected readonly senderRules = BOT_SENDER_RULES;
    protected readonly senderHints = BOT_SENDER_HINTS;
    protected readonly senderLimitText = `Up to ${ALLOWED_SOURCE_ENTRIES_MAX} entries`;
    protected readonly integrationModeOptions = INTEGRATION_MODE_OPTIONS;
    /**
     * The mode switch's pick, apart from the form (Save never sends it): it leads `integrationMode`, and goes back to it
     * when a switch is cancelled or fails.
     */
    protected readonly integrationModeControl = new FormControl<IntegrationMode>(this.integrationMode(), {
        nonNullable: true,
    });
    // Public because the spec drives it; the template binds it too.
    readonly form = new FormGroup({
        name: new FormControl('', { nonNullable: true, validators: [Validators.required, notWhitespaceValidator()] }),
        bot_display_name: new FormControl(CHAT_BOT_DISPLAY_NAME_DEFAULT, {
            nonNullable: true,
            validators: this.publicName(),
        }),
        operator_display_name: new FormControl(CHAT_BINDING_DEFAULTS.operator_display_name, {
            nonNullable: true,
            validators: this.publicName(),
        }),
        graph_id: new FormControl<number | null>(null, { validators: [Validators.required] }),
        // One origin per row; the list control trims them, drops the empty rows and validates them.
        allowed_origins: new FormControl<string[]>([], { nonNullable: true }),
        identity_mode: new FormControl<ChatIdentityMode>('anonymous', { nonNullable: true }),
        history_window: new FormControl<number | null>(20, { validators: [Validators.required, Validators.min(0)] }),
        max_message_length: new FormControl<number | null>(4000, {
            validators: [Validators.required, Validators.min(1)],
        }),
        max_turns: new FormControl<number | null>(200, { validators: [Validators.required, Validators.min(0)] }),
        token_budget_per_conversation: new FormControl<number | null>(null, {
            validators: [Validators.required, Validators.min(1), this.withinCap('token_budget_per_conversation')],
        }),
        daily_token_budget: new FormControl<number | null>(null, {
            validators: [Validators.required, Validators.min(1), this.withinCap('daily_token_budget')],
        }),
        messages_per_minute: new FormControl<number | null>(10, {
            validators: [Validators.required, Validators.min(0)],
        }),
        on_budget_exhausted: new FormControl<ChatBudgetExhaustedBehaviour>('reply', { nonNullable: true }),
        budget_exhausted_message: new FormControl(CHAT_BINDING_DEFAULTS.budget_exhausted_message, {
            nonNullable: true,
        }),
        handoff_enabled: new FormControl(true, { nonNullable: true }),
        style: new FormControl<ChatConversationStyle>(CHAT_BINDING_DEFAULTS.style, { nonNullable: true }),
        // The inactivity rules; on create they come from the server's defaults (`applyLimits`).
        response_time_minutes: new FormControl<number | null>(null, {
            validators: [Validators.required, Validators.min(1), this.withinDurationCap('response_time_seconds')],
        }),
        on_response_timeout: new FormControl<ChatResponseTimeoutAction | null>(null, {
            validators: [Validators.required],
        }),
        handback_message: new FormControl<string | null>(null),
        // Support only: disabled on an Ongoing desk, where it shows as Never.
        close_after_hours: new FormControl<number | null>(null, {
            validators: [Validators.required, Validators.min(1), this.withinDurationCap('close_after_seconds')],
        }),
        // The bridge, on a desk's settings only; the server checks the URL (https, a public host).
        delivery_url: new FormControl('', { nonNullable: true }),
        bot_source_mode: new FormControl<ChatBotSourceMode>('any', { nonNullable: true }),
        // One network per row, as typed; in use (enabled) only while the mode is `list`, which needs one at least.
        bot_allowed_source_cidrs: new FormControl<string[]>([], {
            nonNullable: true,
            validators: [Validators.required],
        }),
    });
    // Declared after the form on purpose: they follow its controls.
    readonly isOngoing = toSignal(this.form.controls.style.valueChanges.pipe(map((style) => style === 'ongoing')), {
        initialValue: false,
    });
    readonly responseTimeoutAction = toSignal(this.form.controls.on_response_timeout.valueChanges, {
        initialValue: null,
    });
    // Every edit, disabled controls included.
    private readonly formValue = toSignal(this.form.valueChanges.pipe(map(() => this.form.getRawValue())), {
        initialValue: this.form.getRawValue(),
    });
    /**
     * What saving the edited rules does to the desk's existing conversations, said before the save: the chat service
     * applies changed rules to them on its next timer passes. Only a change that acts on them counts, so only on a
     * desk's settings: switching to Support or a shorter close after closes the conversations silent for longer;
     * switching to hand back, or a shorter response time with hand back, hands back visitors who have waited longer.
     * A shorter response time with mark overdue only marks rows in this UI, and keep waiting does nothing.
     */
    readonly backlogEffects = computed((): string[] => {
        const values = this.formValue();
        const saved = this.binding();
        if (!saved) return [];
        const effects: string[] = [];
        const closeAfter = this.durationSeconds('close_after_seconds');
        if (values.style === 'support' && closeAfter !== null) {
            if (saved.style !== 'support' || closeAfter < saved.close_after_seconds) {
                const silence = this.durationText('close_after_seconds', closeAfter);
                effects.push(`Conversations with no message for more than ${silence} close.`);
            }
        }
        const responseTime = this.durationSeconds('response_time_seconds');
        if (values.on_response_timeout === 'handback' && responseTime !== null) {
            if (saved.on_response_timeout !== 'handback' || responseTime < saved.response_time_seconds) {
                const waited = this.durationText('response_time_seconds', responseTime);
                const notice = values.handback_message?.trim() ? ', with the hand-back notice' : '';
                // The waiting set includes taken conversations whose visitor wrote again: a hand back ends the hold.
                effects.push(
                    `Visitors who have waited for a person for more than ${waited} go back to the bot, including ones ` +
                        `an operator has taken over${notice}.`
                );
            }
        }
        return effects;
    });
    protected readonly botSourceMode = computed(() => this.formValue().bot_source_mode);
    protected readonly botSenders = computed(() => this.formValue().bot_allowed_source_cidrs);
    /**
     * Why the allowed senders cannot be saved, said under them: the server's refusal, else an empty list (`list` needs
     * an entry; said at once, as it is why Save stops on this tab).
     */
    protected readonly botSenderError = computed((): string | null => {
        const refusal = this.botSenderRefusal();
        if (refusal) return refusal;
        return this.botSourceMode() === 'list' && this.botSenders().length === 0 ? EMPTY_SENDER_LIST_MESSAGE : null;
    });
    protected readonly botKeyStatus = computed(() =>
        this.binding()?.bot_api_enabled ? 'Bot key is set' : "No bot key: your bot's calls are refused."
    );
    /** Said on General too: the style is switched there, and the Inactivity tab may never be opened. */
    readonly isSwitchingToSupport = computed(
        () => this.binding()?.style === 'ongoing' && this.formValue().style === 'support'
    );
    /**
     * The fewest conversations of one visitor that use up the desk's daily budget, said under the two budgets; null
     * (no hint) while either is empty or not a positive number. The per-conversation budget is only checked before a
     * run and each run may spend all of it, so one conversation can spend almost twice the budget.
     */
    readonly budgetSharingHint = computed((): string | null => {
        const { token_budget_per_conversation: perConversation, daily_token_budget: perDesk } = this.formValue();
        if (!isPositiveNumber(perConversation) || !isPositiveNumber(perDesk)) return null;
        const conversations = Math.ceil(perDesk / (2 * perConversation));
        const noun = conversations === 1 ? 'conversation' : 'conversations';
        return (
            `One visitor can use up this desk's daily budget in as few as ` +
            `${formatNumber(conversations, this.locale)} ${noun}.`
        );
    });

    private readonly chatApi = inject(ChatApiService);
    private readonly permissionsService = inject(PermissionsService);
    private readonly dialogRef = inject<DialogRef<ChatBinding>>(DialogRef);
    private readonly confirmationDialogService = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly locale = inject(LOCALE_ID);
    private readonly document = inject(DOCUMENT);
    private readonly injector = inject(Injector);
    private readonly idPrefix = `bindings-dialog-${nextDialogId++}`;
    // The origins the desk had when opened, normalized; `originError` lets them pass unchecked. Empty on create.
    private savedOrigins: ReadonlySet<string> = new Set();
    /**
     * The seconds each duration control was filled with (the desk's, or the server's default on create). An untouched
     * control sends them as they are, so a value that is no whole number of units is never rounded into the PATCH.
     */
    private readonly filledSeconds: Partial<Record<DurationField, number>> = {};
    /** While a switch asks to turn the other mode off, and while it does: another pick is ignored meanwhile. */
    private isSwitchingMode = false;
    /**
     * The server's create defaults and caps (budgets, inactivity rules); null until loaded (or on failure), leaving
     * those fields to fill in.
     */
    // Declared after the injected fields on purpose: its initializer uses chatApi and toastService.
    readonly limits = toSignal(
        this.chatApi.getBindingLimits().pipe(
            catchError((error: HttpErrorResponse) => {
                this.toastService.error(extractHttpErrorMessage(error));
                return EMPTY;
            })
        ),
        { initialValue: null }
    );
    // Read-only without chats:update (only the mode in use shows), and still while a request of either mode is under
    // way: a bot key created meanwhile would land in a hidden mode (shown once), a Telegram change leave both in use.
    // Still during a save too: a turn-off then would race it.
    private readonly syncModeSwitch = effect(() => {
        setEnabled(
            this.integrationModeControl,
            this.canUpdate() && !this.isChangingOutsideSave() && !this.isSubmitting()
        );
    });
    // A form opened before the limits arrived is checked against the caps once they do; on create, every field they
    // have a default for that the user has not filled in yet takes it.
    private readonly applyLimits = effect(() => {
        const defaults = this.limits()?.defaults;
        untracked(() => {
            if (defaults && this.isCreating()) this.fillUntouched(defaults);
            CAPPED_CONTROLS.forEach((name) => this.form.controls[name].updateValueAndValidity());
        });
    });

    constructor() {
        // A number field turns red while a typed value is out of its range, so its reason shows then too, not on blur.
        for (const name of CAPPED_CONTROLS) {
            const control = this.form.controls[name];
            control.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
                if (control.dirty) control.markAsTouched();
            });
        }
        this.form.controls.bot_source_mode.valueChanges
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.syncBotApiControls());
        // A refusal of the senders is about what was sent: an edit of them takes it away (as a field's own clears).
        merge(this.form.controls.bot_source_mode.valueChanges, this.form.controls.bot_allowed_source_cidrs.valueChanges)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.botSenderRefusal.set(null));
        // Close after applies to Support only: on Ongoing it is out of the form's checks and shows as Never.
        this.form.controls.style.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((style) => {
            const closeAfter = this.form.controls.close_after_hours;
            if (style === 'ongoing') closeAfter.disable({ emitEvent: false });
            else closeAfter.enable({ emitEvent: false });
        });
        // The contract of the picked flow, checked live; a newer pick or a cleared flow cancels the pending check.
        this.form.controls.graph_id.valueChanges
            .pipe(
                // The fix belongs to the flow it was checked for. A check of the same flow again (after a fix) keeps
                // it, so a failed check leaves the errors and the fix of the last one that answered, together.
                tap((graphId) => {
                    if (this.contractGaps()?.graphId !== graphId) this.contractGaps.set(null);
                }),
                switchMap((graphId) => (graphId === null ? of(NO_CONTRACT_CHECK) : this.checkContract(graphId))),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(({ errors, gaps }) => {
                this.contractErrors.set(errors);
                this.contractGaps.set(gaps);
            });
        this.integrationModeControl.valueChanges
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((mode) => this.switchIntegrationMode(mode));
        const binding = this.binding();
        if (binding) this.fillFrom(binding);
        else this.fillDefaults();
        this.syncBotApiControls();
    }

    submit(): void {
        // First: Enter while busy leaves an invalid form as it is (no fields marked, no tab jump).
        if (this.isSubmitting() || this.isChangingOutsideSave()) return;
        if (this.form.invalid) {
            this.form.markAllAsTouched();
            this.showFirstInvalidTab();
            return;
        }
        const editing = this.binding();
        const values = this.formValues();
        const request$: Observable<ChatBinding | ChatBindingWithSecret> = editing
            ? this.chatApi.updateBinding(editing.id, bindingPatch(editing, values))
            : this.chatApi.createBinding(values);

        this.isSubmitting.set(true);
        this.errorMessage.set(null);
        this.fieldRefusalAnnouncement.set('');
        request$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: (binding) => {
                this.isSubmitting.set(false);
                this.remember(binding);
                if (!binding.is_active && binding.contract_errors.length)
                    this.toastService.warning(PAUSED_ON_SAVE_MESSAGE);
                const secret = 'identity_secret' in binding ? binding.identity_secret : null;
                if (secret) this.revealedSecret.set(secret);
                // A bot key created or rotated here is shown once too, so it stays on screen instead of closing.
                if (secret || this.revealedBotKey()) this.showsIssuedKeys.set(true);
                else this.close();
            },
            error: (error: HttpErrorResponse) => {
                this.isSubmitting.set(false);
                const errors = extractApiErrors(error);
                if (this.showCapRefusal(errors[0])) return;
                const { byField, rest } = fieldRefusals(errors);
                if (byField.size) {
                    this.showFieldRefusals(byField);
                    // Refusals the dialog cannot place on a field still show, in the banner.
                    if (rest.length) this.errorMessage.set(rest.join(' '));
                    return;
                }
                this.errorMessage.set(extractHttpErrorMessage(error));
            },
        });
    }

    /** Replaces the public key after a confirm; Save and closing wait for its answer (`isRotatingPublicKey`). */
    rotateKey(): void {
        const binding = this.binding();
        if (!binding || this.isSubmitting() || this.isChangingOutsideSave()) return;
        this.confirmationDialogService
            .confirm({
                title: 'Rotate public key',
                message: `Embeds using the current key of <strong>${escapeHtml(binding.name)}</strong> stop working until updated. Existing conversations keep working.`,
                confirmText: 'Rotate',
                cancelText: 'Cancel',
                type: 'danger',
            })
            .pipe(
                // Checked again: a save or another side change may have started while the confirm was open.
                filter((confirmed) => confirmed === true && !this.isSubmitting() && !this.isChangingOutsideSave()),
                switchMap(() => {
                    this.isRotatingPublicKey.set(true);
                    return this.chatApi.rotateKey(binding.id);
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (updated) => {
                    this.isRotatingPublicKey.set(false);
                    this.applySideChanges(pickFields(updated, PUBLIC_KEY_FIELDS));
                    this.toastService.success('Public key rotated');
                },
                error: (error: HttpErrorResponse) => {
                    this.isRotatingPublicKey.set(false);
                    this.toastService.error(extractHttpErrorMessage(error));
                },
            });
    }

    /** Creates the desk's first bot key, shown once on the tab. Never while Telegram is connected: one of them. */
    createBotKey(): void {
        const binding = this.binding();
        if (!binding || binding.telegram || this.isChangingBotKey() || this.isSubmitting()) return;
        this.isChangingBotKey.set(true);
        this.chatApi
            .createBotKey(binding.id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: ({ bot_key }: ChatBotKey) => {
                    this.isChangingBotKey.set(false);
                    this.revealedBotKey.set(bot_key);
                    this.setBotApiEnabled(true);
                    this.moveFocusAfterBotKeyChange(() => this.botKeyCopyField()?.focusCopyButton());
                },
                error: (error: HttpErrorResponse) => this.showBotKeyFailure(error),
            });
    }

    /** Replaces the bot key after a confirm: the current one stops working at once. */
    rotateBotKey(): void {
        this.confirmationDialogService
            .confirm({
                title: 'Rotate bot key?',
                message: 'The current key stops working at once.',
                confirmText: 'Rotate',
                cancelText: 'Cancel',
                type: 'danger',
            })
            .pipe(
                filter((confirmed) => confirmed === true),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.createBotKey());
    }

    /** Removes the bot key after a confirm: the bot's calls are refused until a new key is created. */
    turnOffBotApi(): void {
        this.confirmAndRemoveBotKey(TURN_OFF_BOT_API_CONFIRMATION).subscribe((removed) => {
            if (removed) this.moveFocusAfterBotKeyChange(() => this.createBotKeyButton()?.focus());
        });
    }

    /** Telegram connected or disconnected the desk: shown here, and handed to the opener on close, like a save. */
    onTelegramChange(updated: ChatBinding): void {
        this.applySideChanges(pickFields(updated, TELEGRAM_FIELDS));
    }

    close(): void {
        if (this.isChangingOutsideSave()) return;
        this.dialogRef.close(this.saved() ?? undefined);
    }

    /** Checks the picked flow's contract again, through the live check (the same flow, emitted once more). */
    recheckContract(): void {
        this.form.controls.graph_id.updateValueAndValidity();
    }

    /**
     * Whether a field shows its invalid state: when `app-validation-errors` says its errors under it. Not a signal:
     * the template re-reads it, as the control's state is not one.
     */
    protected showsError(name: BindingControl): boolean {
        const control = this.form.controls[name];
        return control.invalid && control.touched;
    }

    /** The id of the warning about existing conversations, which describes Save while it applies. */
    protected backlogWarningId(): string {
        return `${this.idPrefix}-backlog`;
    }

    /** The id of the delivery URL's hint, which describes the field. */
    protected deliveryUrlHintId(): string {
        return `${this.idPrefix}-bot-api-delivery-url-hint`;
    }

    /** The id of a style card's title (which names its radio) or its line (which describes it). */
    protected styleTextId(style: ChatConversationStyle, part: 'name' | 'description'): string {
        return `${this.idPrefix}-style-${style}-${part}`;
    }

    // "24 hours", "1 minute": a duration in the unit it is typed in.
    private durationText(field: DurationField, seconds: number): string {
        const { seconds: unitSeconds, name, singularName } = DURATION_UNITS[field];
        const units = toUnits(seconds, unitSeconds);
        return `${formatNumber(units, this.locale)} ${units === 1 ? singularName : name}`;
    }

    /**
     * The desk now has a bot key, or no longer has one; the answer carries no binding, so the shown one is updated here
     * and handed to the opener on close, like a save. Removing the key clears the delivery status, as the server does.
     */
    private setBotApiEnabled(enabled: boolean): void {
        this.applySideChanges(
            enabled
                ? { bot_api_enabled: true }
                : { bot_api_enabled: false, delivery_failing_since: null, delivery_last_error: '' }
        );
    }

    /**
     * An action outside Save changed `changes` on the server: the dialog's copy takes only them, so Save still sends
     * just what the form changed; the opener gets them on close too, over what it would get otherwise.
     */
    private applySideChanges(changes: SideActionChanges): void {
        const binding = this.binding();
        if (!binding) return;
        this.binding.set({ ...binding, ...changes });
        this.remember({ ...(this.saved() ?? binding), ...changes });
    }

    /**
     * The switch picked `picked`. With the other mode in use (Telegram connected, or a bot key set), it asks to turn
     * that off first, and shows `picked` only once it is off; a cancel or a failure keeps the mode, and the focus stays
     * on (or goes back to) the picked option. The binding updates as each turn-off does, so the other tabs' unsaved
     * edits stay.
     */
    private switchIntegrationMode(picked: IntegrationMode): void {
        const binding = this.binding();
        if (!binding || this.isSwitchingMode || picked === this.integrationMode()) return;
        const turnOff$ = this.turnOffOtherMode(binding, picked);
        if (!turnOff$) {
            this.integrationMode.set(picked);
            return;
        }
        // The switch is disabled only while the turn-off's request is under way (`syncModeSwitch`), not during the
        // confirm, so the confirm can hand the focus back to the option the user picked.
        this.isSwitchingMode = true;
        turnOff$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((turnedOff) => {
            this.isSwitchingMode = false;
            if (!turnedOff) {
                this.integrationModeControl.setValue(this.integrationMode(), { emitEvent: false });
                this.refocusPickedMode(picked);
                return;
            }
            this.integrationMode.set(picked);
            this.moveFocusAfterModeSwitch(picked);
        });
    }

    /** Turns off the mode in use before `picked` shows, after a confirm; null when none is in use. */
    private turnOffOtherMode(binding: ChatBinding, picked: IntegrationMode): Observable<boolean> | null {
        if (picked === 'bridge' && binding.telegram) {
            const connection = this.telegramConnection();
            if (!connection) return of(false);
            return connection.confirmAndDisconnect({
                title: 'Switch to Bridge?',
                message:
                    `Disconnect Telegram bot <strong>@${escapeHtml(binding.telegram.bot_username)}</strong> to use ` +
                    'the bridge? It stops answering on this desk.',
                confirmText: 'Disconnect',
                cancelText: 'Cancel',
                type: 'danger',
            });
        }
        if (picked === 'telegram' && binding.bot_api_enabled) {
            return this.confirmAndRemoveBotKey(SWITCH_TO_TELEGRAM_CONFIRMATION);
        }
        return null;
    }

    /**
     * A failed turn-off disabled the switch while it ran, so the focus fell to the page (or to the failed mode's own
     * control): it goes back to the option the user picked. Left alone when the user moved it out of the tab.
     */
    private refocusPickedMode(picked: IntegrationMode): void {
        afterNextRender(
            () => {
                if (!isFocusWithinOrLost(this.document, this.integrationTab()?.nativeElement)) return;
                this.integrationModeSwitch()?.focusOption(picked);
            },
            { injector: this.injector }
        );
    }

    /** Once the picked mode shows, the focus goes to its first control: the token field, or the messages endpoint. */
    private moveFocusAfterModeSwitch(mode: IntegrationMode): void {
        afterNextRender(
            () => {
                if (!isFocusWithinOrLost(this.document, this.integrationTab()?.nativeElement)) return;
                if (mode === 'telegram') this.telegramConnection()?.focusTokenField();
                else this.messagesEndpointField()?.focusCopyButton();
            },
            { injector: this.injector }
        );
    }

    /**
     * Removes the bot key once the user confirms `confirmation`. Emits true once removed, false when cancelled or
     * refused (a toast says why).
     */
    private confirmAndRemoveBotKey(confirmation: ConfirmationDialogData): Observable<boolean> {
        const binding = this.binding();
        if (!binding || this.isSubmitting()) return of(false);
        return this.confirmationDialogService.confirm(confirmation).pipe(
            switchMap((confirmed) => {
                if (confirmed !== true || this.isChangingBotKey() || this.isSubmitting()) return of(false);
                this.isChangingBotKey.set(true);
                return this.chatApi.deleteBotKey(binding.id).pipe(
                    tap(() => {
                        this.isChangingBotKey.set(false);
                        this.revealedBotKey.set(null);
                        this.setBotApiEnabled(false);
                        this.toastService.success('Bot API turned off');
                    }),
                    map(() => true),
                    catchError((error: HttpErrorResponse) => {
                        this.showBotKeyFailure(error);
                        return of(false);
                    })
                );
            }),
            takeUntilDestroyed(this.destroyRef)
        );
    }

    /**
     * Once the tab is redrawn after a key action, moves the focus to the control that follows it: the button pressed is
     * gone or was disabled meanwhile, so the focus would fall to the page. Left alone when the user moved it elsewhere.
     */
    private moveFocusAfterBotKeyChange(focus: () => void): void {
        afterNextRender(
            () => {
                if (isFocusWithinOrLost(this.document, this.botKeySection()?.nativeElement)) focus();
            },
            { injector: this.injector }
        );
    }

    private showBotKeyFailure(error: HttpErrorResponse): void {
        this.isChangingBotKey.set(false);
        this.toastService.error(extractHttpErrorMessage(error));
    }

    /**
     * Without chats:update the bridge is read-only. The sender list is in use, and checked, only while the mode is
     * Only these addresses; with Any address the server stores none.
     */
    private syncBotApiControls(): void {
        const {
            delivery_url: deliveryUrl,
            bot_source_mode: mode,
            bot_allowed_source_cidrs: senders,
        } = this.form.controls;
        const editable = this.canUpdate();
        setEnabled(deliveryUrl, editable);
        setEnabled(mode, editable);
        setEnabled(senders, editable && mode.value === 'list');
    }

    // The secret is shown once, here: the opener gets the binding without it.
    private remember(binding: ChatBinding | ChatBindingWithSecret): void {
        const saved: Partial<ChatBindingWithSecret> = { ...binding };
        delete saved.identity_secret;
        this.saved.set(saved as ChatBinding);
    }

    /**
     * A `budget_above_cap` or `duration_above_cap` refusal on the field it names, with the deployment's max (a
     * duration's in its unit); false for any other body, and for a malformed one (unknown field, no numeric max), which
     * the banner says instead. A control error clears itself on the next edit of that field; touched, so it shows.
     */
    private showCapRefusal(error: ApiErrorDetail | undefined): boolean {
        const max = error?.context?.['max'];
        if (!error || typeof max !== 'number') return false;
        const budgetField = BUDGET_FIELDS.find((field) => field === error.attr);
        const durationField = DURATION_FIELDS.find((field) => field === error.attr);
        if (error.code === 'budget_above_cap' && budgetField) {
            const control = this.form.controls[budgetField];
            control.setErrors({ budgetAboveCap: this.budgetCapError(max) });
            control.markAsTouched();
        } else if (error.code === 'duration_above_cap' && durationField) {
            const { control: name, seconds } = DURATION_UNITS[durationField];
            const control = this.form.controls[name];
            control.setErrors({
                durationAboveCap: this.durationCapError(durationField, Math.floor(max / seconds)),
            });
            control.markAsTouched();
        } else {
            return false;
        }
        this.showFirstInvalidTab();
        return true;
    }

    /** Each refusal under its field (on its tab), said once for screen readers; the dialog stays open. */
    private showFieldRefusals(byField: ReadonlyMap<RefusedField, string>): void {
        byField.forEach((message, field) => {
            const control = field === 'senders' ? this.senderControlInUse() : this.form.controls[field];
            // The server's word on what was sent, said under the field; clears itself on the next edit of that field.
            control.setErrors({ serverRefusal: message });
            control.markAsTouched();
        });
        this.botSenderRefusal.set(byField.get('senders') ?? null);
        this.showFirstInvalidTab();
        this.fieldRefusalAnnouncement.set(
            [...byField].map(([field, message]) => `${REFUSED_FIELD_LABELS[field]}: ${message}`).join(' ')
        );
    }

    /**
     * The senders' control a refusal of them sits on, keeping Save from sending them unchanged: the list while it is in
     * use, else the mode (a disabled control holds no error).
     */
    private senderControlInUse(): AbstractControl {
        const { bot_source_mode: mode, bot_allowed_source_cidrs: senders } = this.form.controls;
        return senders.enabled ? senders : mode;
    }

    // A field on a hidden tab would block Save without the user seeing why. Creating shows General alone, so an invalid
    // field elsewhere is a default that never arrived (the limits failed to load) or was refused: said above the form.
    private showFirstInvalidTab(): void {
        const tab = this.tabs().find(({ controls }) => controls.some((name) => this.form.controls[name].invalid));
        if (tab) {
            this.activeTab.set(tab.id);
            // The Integration tab's fields are the bridge's: shown, or the field blocking Save stays out of sight.
            if (tab.id === 'integration') this.showBridgeFields();
        } else if (this.form.invalid && this.isCreating()) {
            this.errorMessage.set(DEFAULTS_MISSING_MESSAGE);
        }
    }

    // Shows the bridge without turning Telegram off: the user still has to fix the field before anything is saved.
    private showBridgeFields(): void {
        this.integrationMode.set('bridge');
        this.integrationModeControl.setValue('bridge', { emitEvent: false });
    }

    private fillDefaults(): void {
        // Nullable controls reset to null, so the defaults are restated here; the server's come in `applyLimits`.
        this.form.reset({
            ...CHAT_BINDING_DEFAULTS,
            name: '',
            bot_display_name: CHAT_BOT_DISPLAY_NAME_DEFAULT,
            graph_id: null,
        });
    }

    private fillFrom(binding: ChatBinding): void {
        // Stored errors first: the reset re-checks the flow live and replaces them with the current ones.
        this.contractErrors.set(binding.contract_errors);
        // Before the reset, which validates the origins against this set.
        this.savedOrigins = new Set(binding.allowed_origins.map(normalizeOrigin));
        // reset() reads only the keys the form has; id, public_key and the rest are ignored. The durations are typed in
        // other units than the binding's seconds; a stored single-address sender shows as typed, without its prefix.
        this.form.reset({
            ...binding,
            bot_allowed_source_cidrs: binding.bot_allowed_source_cidrs.map(displayedSenderEntry),
        });
        for (const field of DURATION_FIELDS) this.fillDuration(field, binding[field]);
    }

    // On create, what the user has not filled in yet takes the server's default.
    private fillUntouched(defaults: ChatBindingLimits['defaults']): void {
        for (const field of BUDGET_FIELDS) {
            const control = this.form.controls[field];
            if (control.pristine && control.value === null) control.setValue(defaults[field]);
        }
        for (const field of DURATION_FIELDS) {
            const control = this.form.controls[DURATION_UNITS[field].control];
            if (control.pristine && control.value === null) this.fillDuration(field, defaults[field]);
        }
        const { on_response_timeout: action, handback_message: notice, style } = this.form.controls;
        if (action.pristine && action.value === null) action.setValue(defaults.on_response_timeout);
        if (notice.pristine && notice.value === null) notice.setValue(defaults.handback_message);
        // Never null, so pristine alone: a style the user picked before the limits arrived stays.
        if (style.pristine) style.setValue(defaults.style);
    }

    // Shown in whole units, at least one; the seconds are kept for an untouched control (see `filledSeconds`).
    private fillDuration(field: DurationField, seconds: number): void {
        const { control, seconds: unitSeconds } = DURATION_UNITS[field];
        this.filledSeconds[field] = seconds;
        this.form.controls[control].setValue(toUnits(seconds, unitSeconds));
    }

    /**
     * A duration in seconds: as filled while untouched or not in use (close after on Ongoing), else as typed. Null
     * when neither is known (an Ongoing desk created while the limits failed to load).
     */
    private durationSeconds(field: DurationField): number | null {
        const { control: name, seconds } = DURATION_UNITS[field];
        const control = this.form.controls[name];
        const filled = this.filledSeconds[field];
        if (filled !== undefined && (control.pristine || control.disabled)) return filled;
        return control.disabled || control.value === null ? (filled ?? null) : control.value * seconds;
    }

    /** Contract errors of a flow; a missing flow is one error, any other failure is a toast and keeps the shown ones. */
    private checkContract(graphId: number): Observable<CheckedContract> {
        return this.chatApi.checkContract(graphId).pipe(
            map(({ contract_errors, contract_missing }) => ({
                errors: contract_errors,
                gaps: hasContractGaps(contract_missing) ? { graphId, missing: contract_missing } : null,
            })),
            catchError((error: HttpErrorResponse) => {
                if (extractErrorCode(error) === 'unknown_flow') {
                    return of({ errors: [extractServerMessage(error) ?? 'The flow no longer exists.'], gaps: null });
                }
                this.toastService.error(extractHttpErrorMessage(error));
                return EMPTY;
            })
        );
    }

    /** The binding fields, one by one: the duration controls are typed in other units and go out as seconds. */
    private formValues(): ChatBindingInput {
        const raw = this.form.getRawValue();
        const closeAfter = this.durationSeconds('close_after_seconds');
        // Validators.required guarantees the numeric controls, graph_id, the action and the response time are set.
        return {
            name: raw.name,
            bot_display_name: raw.bot_display_name,
            operator_display_name: raw.operator_display_name,
            graph_id: raw.graph_id as number,
            allowed_origins: raw.allowed_origins,
            identity_mode: raw.identity_mode,
            history_window: raw.history_window as number,
            max_message_length: raw.max_message_length as number,
            max_turns: raw.max_turns as number,
            messages_per_minute: raw.messages_per_minute as number,
            token_budget_per_conversation: raw.token_budget_per_conversation as number,
            daily_token_budget: raw.daily_token_budget as number,
            on_budget_exhausted: raw.on_budget_exhausted,
            budget_exhausted_message: raw.budget_exhausted_message,
            handoff_enabled: raw.handoff_enabled,
            style: raw.style,
            response_time_seconds: this.durationSeconds('response_time_seconds') as number,
            on_response_timeout: raw.on_response_timeout as ChatResponseTimeoutAction,
            // Never filled (a create while the limits failed to load): left out, as an empty one would post nothing.
            ...(raw.handback_message === null ? {} : { handback_message: raw.handback_message }),
            ...(closeAfter === null ? {} : { close_after_seconds: closeAfter }),
            // Creating shows no Integration tab: the server's defaults stand. `any` sends no senders, whatever was typed.
            ...(this.isCreating()
                ? {}
                : {
                      delivery_url: raw.delivery_url.trim(),
                      bot_source_mode: raw.bot_source_mode,
                      bot_allowed_source_cidrs: raw.bot_source_mode === 'list' ? raw.bot_allowed_source_cidrs : [],
                  }),
        };
    }

    /**
     * The chat service's rules for a name visitors see, checked on the name as it will store it (NFC, then stripped):
     * blank is refused (`required`); too long or with a refused character, the reason is `publicName`. The service
     * still decides. While editing, only a typed name is checked against the rules: the PATCH never sends an untouched
     * one, so a name stored before them must not block other edits.
     */
    private publicName(): ValidatorFn {
        return (control: AbstractControl<string>): ValidationErrors | null => {
            const name = normalizePublicName(control.value ?? '');
            if (!name) return { required: true };
            if (!control.dirty && !this.isCreating()) return null;
            const error = publicNameError(name);
            return error ? { publicName: error } : null;
        };
    }

    /** A typed duration above the deployment cap, as `withinCap` does for budgets, worded in the control's unit. */
    private withinDurationCap(field: DurationField): ValidatorFn {
        return (control: AbstractControl<number | null>): ValidationErrors | null => {
            if (!control.dirty || typeof control.value !== 'number') return null;
            const cap = this.limits()?.caps[field];
            if (cap === undefined) return null;
            const max = Math.floor(cap / DURATION_UNITS[field].seconds);
            return control.value > max ? { durationAboveCap: this.durationCapError(field, max) } : null;
        };
    }

    /** Same error as `showCapRefusal` puts for the server's `budget_above_cap`. */
    private withinCap(field: BudgetField): ValidatorFn {
        return (control: AbstractControl<number | null>): ValidationErrors | null => {
            // Only a typed budget is checked: the PATCH never sends an untouched one, so a stored budget above a
            // lowered cap must not block other edits. Runs during form construction too, before `limits` exists.
            if (!control.dirty || typeof control.value !== 'number') return null;
            const cap = this.limits()?.caps[field];
            return cap !== undefined && control.value > cap ? { budgetAboveCap: this.budgetCapError(cap) } : null;
        };
    }

    // Worded here, so `app-validation-errors` says it as it is.
    private budgetCapError(max: number): string {
        return `At most ${formatNumber(max, this.locale)} on this deployment.`;
    }

    // Same as `budgetCapError`, in the unit the duration is typed in.
    private durationCapError(field: DurationField, max: number): string {
        return `At most ${formatNumber(max, this.locale)} ${DURATION_UNITS[field].name} on this deployment.`;
    }
}

function pickFields<Field extends keyof ChatBinding>(
    binding: ChatBinding,
    fields: readonly Field[]
): Pick<ChatBinding, Field> {
    const picked: Partial<Pick<ChatBinding, Field>> = {};
    for (const field of fields) picked[field] = binding[field];
    return picked as Pick<ChatBinding, Field>;
}

// Whole units, at least one: a duration is never shown as zero.
function toUnits(seconds: number, unitSeconds: number): number {
    return Math.max(1, Math.round(seconds / unitSeconds));
}

// Silent: the caller follows the state it sets, and the value does not change.
function setEnabled(control: AbstractControl, enabled: boolean): void {
    if (enabled) control.enable({ emitEvent: false });
    else control.disable({ emitEvent: false });
}

function isPositiveNumber(value: number | null): value is number {
    return typeof value === 'number' && Number.isFinite(value) && value > 0;
}

/**
 * The server's refusals that name one of the dialog's text fields or the allowed senders: `bot_name_taken` (the bot
 * name is an operator's alias on the desk) and the `validation_error` entries keyed by a field (a refused character, a
 * name too long, a malformed sender). `rest` is every other validation entry, to say in the banner.
 */
function fieldRefusals(errors: readonly ApiErrorDetail[]): { byField: Map<RefusedField, string>; rest: string[] } {
    const byField = new Map<RefusedField, string>();
    const rest: string[] = [];
    for (const { code, detail, attr } of errors) {
        if (code === 'bot_name_taken' && attr === 'bot_display_name') {
            byField.set('bot_display_name', detail);
        } else if (code === 'validation_error') {
            const field = refusedField(attr);
            const text = validationReason(detail);
            if (field && !byField.has(field)) byField.set(field, text);
            else if (!field && text) rest.push(text);
        }
    }
    return { byField, rest };
}

/**
 * The field a refusal names: a text field by the field or a path ending in it ("data.bot_display_name"); the allowed
 * senders by either of their fields anywhere in the path (an entry's "bot_allowed_source_cidrs.3" too).
 */
function refusedField(attr: string | null | undefined): RefusedField | undefined {
    const path = attr?.split('.') ?? [];
    if (path.some((part) => SENDER_FIELDS.includes(part))) return 'senders';
    return TEXT_FIELDS.find((name) => name === path.at(-1));
}
