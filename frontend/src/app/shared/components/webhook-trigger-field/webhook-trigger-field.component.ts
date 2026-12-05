import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    forwardRef,
    inject,
    Injector,
    input,
    OnInit,
    output,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
    ControlValueAccessor,
    FormBuilder,
    NG_VALIDATORS,
    NG_VALUE_ACCESSOR,
    ReactiveFormsModule,
    ValidationErrors,
    Validator,
    Validators,
} from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    ALLOWED_SOURCE_ENTRIES_MAX,
    ALLOWED_SOURCE_ROWS_MAX,
    isWebhookSourceMode,
    isWebhookTriggerOffline,
    TELEGRAM_SOURCE_PRESET,
    WebhookProviderType,
    WebhookSourceMode,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
    WebhookTriggerDraft,
    WebhookTriggerModel,
    webhookTriggerName,
    WebhookTriggerWrite,
} from '@shared/models';

import { SecretsStorageService } from '../../services/secrets/secrets-storage.service';
import { WebhookTriggerService } from '../../services/webhook-trigger/webhook-trigger.service';
import { hiddenSecretOf, lockHiddenSecret } from '../../utils/hidden-secret.util';
import { BinnedSecretNoteComponent } from '../binned-secret-note/binned-secret-note.component';
import { ToggleSwitchComponent } from '../form-controls/toggle-switch/toggle-switch.component';
import { CustomInputComponent } from '../form-input/form-input.component';
import { collectControlIssues, Issue, scrollAndFocusControl } from '../issues-panel';
import { RadioButtonComponent } from '../radio-button/radio-button.component';
import { HiddenSelectValue, SelectComponent, SelectItem } from '../select/select.component';
import { StringListComponent } from '../string-list/string-list.component';
import { TooltipComponent } from '../tooltip/tooltip.component';
import { WebhookLegacyUrlComponent } from '../webhook-legacy-url/webhook-legacy-url.component';
import { WebhookTriggerOfflineTagComponent } from '../webhook-trigger-offline-tag/webhook-trigger-offline-tag.component';
import {
    allowedSenderEntryError,
    displayedSenderEntry,
    isRepeatedSenderEntry,
    REPEATED_SENDER_ENTRY_NOTE,
    senderEntryKey,
} from './allowed-sender-entry.util';

export const WEBHOOK_NAME_PATTERN = /^[A-Za-z0-9\-._~/]*$/;

export const WEBHOOK_PROVIDER_ITEMS: SelectItem[] = [
    { name: 'Ngrok', value: 'ngrok' },
    { name: 'Direct', value: 'direct' },
];

export const WEBHOOK_REGION_ITEMS: SelectItem[] = [
    { name: 'Europe (eu)', value: 'eu' },
    { name: 'United States (us)', value: 'us' },
    { name: 'Asia/Pacific (ap)', value: 'ap' },
];

export const WEBHOOK_AUTH_KIND_ITEMS: SelectItem[] = [
    { name: 'Webhook Node', value: 'webhook' },
    { name: 'Telegram Node', value: 'telegram' },
    { name: 'Twilio', value: 'twilio' },
];

/** The label the issues panel shows for each form control, matching each field's own visible label. */
const CONTROL_LABELS: Record<string, string> = {
    path: 'Path',
    provider_type: 'Provider',
    ngrok_name: 'Ngrok Name',
    ngrok_auth_token_secret_id: 'Ngrok Auth Token',
    auth_kind: 'Auth Strategy',
    auth_secret_id: 'Auth Secret',
    allowed_source_addresses: 'Allowed Senders',
};

/**
 * Validation-error messages surfaced in the issues panel. The field's `validate()` also returns
 * `ngrokNameRequired` / `ngrokAuthTokenRequired` / `authKindRequired`, but those sit on the parent
 * composite control; the panel reads the per-leaf `required` from each inner control instead.
 */
const ERROR_MESSAGES: Record<string, (error: unknown) => string> = {
    required: () => 'This field is required.',
    pattern: () => 'Only letters, digits, and `-._~/` are allowed.',
    allowedSendersRequired: () => 'Add at least one allowed sender, or switch to Any sender.',
    allowedSendersTooMany: () => 'Too many rows: reduce the list to fit the row limit.',
    allowedSendersInvalid: () => 'One or more allowed-sender entries are invalid.',
};

interface SourceModeOption {
    value: WebhookSourceMode;
    label: string;
    /** Shown under the choice while it is picked. */
    hint: string;
}

const SOURCE_MODE_OPTION_BY_VALUE: Readonly<Record<WebhookSourceMode, SourceModeOption>> = {
    any: { value: 'any', label: 'Any sender', hint: 'The secret is the only check.' },
    list: {
        value: 'list',
        label: 'Only these addresses',
        hint: 'Requests from other addresses get 403. The secret is still required.',
    },
};

/** How the Telegram preset entry is named on screen, instead of its stored `preset:telegram`. */
export const TELEGRAM_PRESET_LABEL = 'Telegram (published ranges)';

type Mode = 'existing' | 'new';

let nextFieldId = 0;

@Component({
    selector: 'app-webhook-trigger-field',
    imports: [
        BinnedSecretNoteComponent,
        ReactiveFormsModule,
        CustomInputComponent,
        RadioButtonComponent,
        SelectComponent,
        StringListComponent,
        TooltipComponent,
        ToggleSwitchComponent,
        MatTooltipModule,
        WebhookLegacyUrlComponent,
        WebhookTriggerOfflineTagComponent,
    ],
    templateUrl: './webhook-trigger-field.component.html',
    styleUrls: ['./webhook-trigger-field.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [
        { provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => WebhookTriggerFieldComponent), multi: true },
        { provide: NG_VALIDATORS, useExisting: forwardRef(() => WebhookTriggerFieldComponent), multi: true },
    ],
})
export class WebhookTriggerFieldComponent implements ControlValueAccessor, Validator, OnInit {
    private fb = inject(FormBuilder);
    private service = inject(WebhookTriggerService);
    private secretsStorageService = inject(SecretsStorageService);
    private destroyRef = inject(DestroyRef);
    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

    /** Allow choosing an existing trigger (reference by id). Off for the management create/edit dialog. */
    allowPickExisting = input<boolean>(true);
    /** Require a trigger to be provided (gates the parent form). */
    pathRequired = input<boolean>(true);
    showAuth = input<boolean>(true);
    activeColor = input<string>('var(--accent-color)');
    /** Restrict "Use existing" list to triggers with this auth kind. `null` = no restriction. */
    existingAuthKindFilter = input<WebhookTriggerAuthKind | null>(null);
    /** Show every field as plain text, with no hints inviting a change. */
    readonly = input<boolean>(false);
    /**
     * Shows the Online / Offline switch of a new or edited trigger, and sends the state chosen with it. Off where a
     * trigger is only set up in passing (a channel): the state is then never sent, so a stored one is kept.
     */
    readonly showOnlineSwitch = input<boolean>(false);

    /** Emits the resolved trigger model (the picked existing one, or the inline draft). */
    triggerResolved = output<WebhookTriggerModel | null>();

    private readonly addTelegramButton = viewChild<ElementRef<HTMLButtonElement>>('addTelegramButton');
    private readonly removeTelegramButton = viewChild<ElementRef<HTMLButtonElement>>('removeTelegramButton');
    private readonly senderList = viewChild(StringListComponent);

    mode = signal<Mode>('new');
    providerType = signal<WebhookProviderType | null>(null);
    /** The current path value, mirrored into a signal so computed signals (e.g. `providerRequired`) recompute. */
    private readonly pathValue = signal<string>('');
    /**
     * Provider is only truly required when a trigger will actually be built — i.e. `pathRequired` is on, or the user
     * typed a path. Matches `validate()`, so the UI `*` and the issues panel stay in sync.
     */
    protected readonly providerRequired = computed<boolean>(
        () => this.pathRequired() || this.pathValue().trim().length > 0
    );
    authKindValue = signal<WebhookTriggerAuthKind | null>(null);
    protected readonly authSecretIdValue = signal<number | null>(null);
    private readonly ngrokTokenSecretIdValue = signal<number | null>(null);
    /** The ngrok token of the written-in trigger, as loaded (`null` when it has none). */
    private readonly existingNgrokTokenSecretId = signal<number | null>(null);
    /**
     * The saved ngrok token and auth secret the user can't see, by name. Each is shown locked: the backend keeps it
     * while null is sent back and refuses to replace it.
     */
    protected readonly hiddenNgrokToken = signal<HiddenSelectValue | null>(null);
    protected readonly hiddenAuthSecret = signal<HiddenSelectValue | null>(null);
    triggers = signal<WebhookTriggerModel[]>([]);
    private triggersLoaded = signal(false);
    selectedExistingId = signal<number | null>(null);
    private editingId: number | undefined;
    /** The Online state of the edited trigger as loaded; `null` for a new trigger. */
    private loadedIsEnabled: boolean | null = null;
    protected readonly disabled = signal(false);
    existingAuth = signal<WebhookTriggerAuth | null>(null);
    /** Re-runs the `issues` computation on every form event (value, status, touched). */
    private readonly formTick = signal(0);
    protected readonly sourceModeValue = signal<WebhookSourceMode>('any');
    private readonly senderAddresses = signal<string[]>([]);
    protected readonly hasTelegramPreset = signal(false);
    /**
     * Set while the loaded trigger has a mode the app does not write and the user has not chosen one: the form shows
     * Any sender, but sends no sender fields, so the stored setting stays as it is.
     */
    private readonly keepsStoredSenders = signal(false);
    protected readonly isEnabledValue = signal(true);

    protected readonly sourceModeHint = computed<string>(() => this.sourceModeOption().hint);
    /** The typed entries as the backend counts them: repeats merged (`senderEntryKey`). */
    private readonly distinctSenderKeys = computed<ReadonlySet<string>>(
        () => new Set(this.senderAddresses().map(senderEntryKey))
    );
    private readonly isTelegramPresetTyped = computed<boolean>(() =>
        this.distinctSenderKeys().has(senderEntryKey(TELEGRAM_SOURCE_PRESET))
    );
    /** The distinct addresses the list editor may still hold: the preset takes one entry, unless it is also typed. */
    protected readonly senderAddressLimit = computed<number>(
        () => ALLOWED_SOURCE_ENTRIES_MAX - (this.hasTelegramPreset() && !this.isTelegramPresetTyped() ? 1 : 0)
    );
    /** No room for the Telegram row as a new entry; as a repeat of a typed `preset:telegram` it still fits. */
    protected readonly isSenderListFull = computed<boolean>(
        () => this.distinctSenderKeys().size >= ALLOWED_SOURCE_ENTRIES_MAX && !this.isTelegramPresetTyped()
    );
    /** More rows than one request may send, repeats and the Telegram row included. */
    protected readonly hasTooManySenderRows = computed<boolean>(
        () => this.senderAddresses().length + (this.hasTelegramPreset() ? 1 : 0) > ALLOWED_SOURCE_ROWS_MAX
    );
    /** The Telegram row comes after the typed entries, so it is the later one when one of them is `preset:telegram`. */
    protected readonly isTelegramPresetRepeated = computed<boolean>(
        () => this.hasTelegramPreset() && isRepeatedSenderEntry(TELEGRAM_SOURCE_PRESET, this.senderAddresses())
    );
    /** A `list` trigger needs an entry; said at once, since it is why Save stays disabled. */
    protected readonly isSenderListEmpty = computed<boolean>(
        () => this.senderAddresses().length === 0 && !this.hasTelegramPreset()
    );
    protected readonly senderGroupDescribedBy = computed<string>(() =>
        this.sourceModeValue() === 'list' && (this.isSenderListEmpty() || this.hasTooManySenderRows())
            ? `${this.sourceModeHintId} ${this.senderListErrorId}`
            : this.sourceModeHintId
    );
    /** The read-only form of the setting: its name, or the entries of a list. */
    protected readonly readonlySenderEntries = computed<string[]>(() => {
        if (this.sourceModeValue() !== 'list') return [this.sourceModeOption().label];
        return [...this.senderAddresses(), ...(this.hasTelegramPreset() ? [TELEGRAM_PRESET_LABEL] : [])];
    });
    private readonly sourceModeOption = computed<SourceModeOption>(
        () => SOURCE_MODE_OPTION_BY_VALUE[this.sourceModeValue()]
    );
    /**
     * The issues the panel shows. Walks every leaf control with the shared helper, drops rows that
     * the current mode hides (no `path` required, locked or hidden `auth_kind`), then appends the
     * cross-field errors `validate()` returns — the path pattern and the senders checks.
     */
    readonly issues = computed<Issue[]>(() => {
        this.formTick();
        if (this.mode() === 'existing') return [];

        const leafIssues = collectControlIssues(this.form, CONTROL_LABELS, ERROR_MESSAGES).filter((issue) => {
            if (issue.path === 'path') return this.pathRequired();
            if (issue.path === 'auth_kind') return this.showAuth() && !this.authKindLocked();
            if (issue.path === 'provider_type') return true;
            if (issue.path === 'ngrok_name' || issue.path === 'ngrok_auth_token_secret_id') {
                return this.providerType() === 'ngrok';
            }
            return false;
        });
        const out: Issue[] = [...leafIssues];
        const push = (name: keyof typeof this.form.controls, errorKey: string): void => {
            const formatter = ERROR_MESSAGES[errorKey];
            out.push({
                id: `error:${name}:${errorKey}`,
                type: 'error',
                label: CONTROL_LABELS[name] ?? name,
                title: formatter ? formatter(true) : `${errorKey} is invalid.`,
                path: name,
            });
        };

        // Cross-field errors from `validate()`, attached to the most informative control.
        const path = this.pathValue().trim();
        if (path && !WEBHOOK_NAME_PATTERN.test(path)) {
            // Replace a plain `required` already queued against `path` with the pattern message.
            const existing = out.findIndex((issue) => issue.path === 'path');
            if (existing >= 0) out.splice(existing, 1);
            push('path', 'pattern');
        }
        if ((this.pathRequired() || path) && !this.providerType()) {
            if (!out.some((issue) => issue.path === 'provider_type')) {
                push('provider_type', 'providerRequired');
            }
        }

        // Allowed-senders errors from `validate()` — surfaced against the list control.
        if (this.sourceModeValue() === 'list') {
            if (this.isSenderListEmpty()) {
                push('allowed_source_addresses', 'allowedSendersRequired');
            } else if (this.hasTooManySenderRows()) {
                push('allowed_source_addresses', 'allowedSendersTooMany');
            } else if (this.form.controls.allowed_source_addresses.invalid) {
                push('allowed_source_addresses', 'allowedSendersInvalid');
            }
        }

        return out;
    });

    readonly providerItems = WEBHOOK_PROVIDER_ITEMS;
    /** The same two choices for every provider: switching it never touches the senders. */
    protected readonly sourceModeOptions: SourceModeOption[] = [
        SOURCE_MODE_OPTION_BY_VALUE.any,
        SOURCE_MODE_OPTION_BY_VALUE.list,
    ];
    /**
     * The ngrok token's options: a picked token in the recycle bin keeps its option here only. The trigger's current
     * token stays selectable even when it is missing from the secrets list (e.g. no Secrets read permission), so the
     * pre-selected value still renders instead of looking empty.
     */
    secretItems = computed<SelectItem[]>(() => {
        const items = this.secretsStorageService.selectItems(this.ngrokTokenSecretIdValue());
        const currentTokenId = this.existingNgrokTokenSecretId();
        if (currentTokenId == null || items.some((i) => i.value === currentTokenId)) return items;
        return [{ name: 'Current secret', value: currentTokenId }, ...items];
    });
    readonly regionItems = WEBHOOK_REGION_ITEMS;
    protected readonly authKindItems = WEBHOOK_AUTH_KIND_ITEMS;
    /** The backend refuses to change the kind of an existing auth, so the strategy is fixed once one is set. */
    protected readonly authKindLocked = computed<boolean>(() => this.existingAuth() != null);
    /** Masked current secret of an existing trigger (`null` when it has none). Short secrets have an empty tail. */
    protected readonly existingSecretMask = computed<string | null>(() => {
        const tail = this.existingAuth()?.secret_tail;
        if (tail == null) return null;
        return tail ? `****${tail}` : '********';
    });
    // Keep the trigger's current secret selectable even when it is missing from the secrets list
    // (e.g. no Secrets read permission), so the pre-selected value still renders instead of looking empty.
    protected readonly authSecretItems = computed<SelectItem[]>(() => {
        const items = this.secretsStorageService.selectItems(this.authSecretIdValue());
        const currentSecretId = this.existingAuth()?.secret_id ?? null;
        if (currentSecretId == null || items.some((i) => i.value === currentSecretId)) return items;
        return [
            { name: `Current secret (${this.existingSecretMask() ?? 'unknown'})`, value: currentSecretId },
            ...items,
        ];
    });
    // An older backend sends no secret_id, so the select starts empty; leaving it empty keeps the current secret.
    protected readonly authSecretPlaceholder = computed<string>(() => {
        const mask = this.existingSecretMask();
        return mask ? `Keep current secret (${mask})` : 'Select a secret';
    });
    // Unique per field: the hint, the error and the note the senders controls point at.
    protected readonly sendersIdPrefix = `webhook-trigger-senders-${nextFieldId++}`;
    protected readonly sourceModeHintId = `${this.sendersIdPrefix}-hint`;
    protected readonly senderListErrorId = `${this.sendersIdPrefix}-error`;
    protected readonly telegramPresetNoteId = `${this.sendersIdPrefix}-telegram-note`;
    protected readonly telegramPresetLabel = TELEGRAM_PRESET_LABEL;
    protected readonly senderLimitText = `Up to ${ALLOWED_SOURCE_ENTRIES_MAX} entries, Telegram included`;
    protected readonly senderRowLimitText = `Too many rows: at most ${ALLOWED_SOURCE_ROWS_MAX} can be saved, repeats included.`;
    protected readonly repeatedSenderEntryNote = REPEATED_SENDER_ENTRY_NOTE;
    protected readonly senderEntryError = allowedSenderEntryError;
    protected readonly senderEntryKey = senderEntryKey;
    /** A repeat is only remarked on: the backend keeps one of the same entries, so it never blocks a save. */
    protected readonly senderEntryNote = (entry: string, entriesAbove: readonly string[]): string | null =>
        isRepeatedSenderEntry(entry, entriesAbove) ? REPEATED_SENDER_ENTRY_NOTE : null;
    readonly modeItems: SelectItem[] = [
        { name: 'Create new', value: 'new' },
        { name: 'Use existing', value: 'existing' },
    ];

    form = this.fb.group({
        path: ['', [Validators.required]],
        provider_type: [null as WebhookProviderType | null],
        ngrok_name: [''],
        ngrok_auth_token_secret_id: [null as number | null],
        ngrok_domain: [''],
        ngrok_region: ['eu'],
        auth_kind: [null as WebhookTriggerAuthKind | null, [Validators.required]],
        auth_secret_id: [null as number | null],
        source_mode: ['any' as WebhookSourceMode],
        /** The typed entries of a `list` trigger, without the Telegram preset (`has_telegram_preset`). */
        allowed_source_addresses: [[] as string[]],
        has_telegram_preset: [false],
        /** Online; a new trigger starts online. Sent only with `showOnlineSwitch`. */
        is_enabled: [true],
    });

    existingItems = computed<SelectItem[]>(() => {
        const authFilter = this.existingAuthKindFilter();
        const items = this.triggers()
            .filter((t) => t.provider_type != null)
            .filter((t) => !authFilter || t.auth?.kind === authFilter)
            .map((t) => ({
                name: `${webhookTriggerName(t)} (${t.provider_type ?? 'none'})`,
                value: t.id as number,
            }));
        const selected = this.selectedExistingId();
        // Keep a referenced trigger visible even if it's missing or filtered out so we don't silently drop the binding.
        if (selected != null && !items.some((i) => i.value === selected)) {
            const known = this.triggers().find((t) => t.id === selected);
            items.unshift(
                known
                    ? { name: `${webhookTriggerName(known)} (${known.provider_type ?? 'none'})`, value: selected }
                    : { name: `Unknown / deleted (#${selected})`, value: selected }
            );
        }
        return items;
    });

    selectedExistingTrigger = computed<WebhookTriggerModel | null>(
        () => this.triggers().find((t) => t.id === this.selectedExistingId()) ?? null
    );
    /** The picked existing trigger is switched off, so its URL answers 404. */
    protected readonly isSelectedExistingOffline = computed<boolean>(() => {
        const trigger = this.selectedExistingTrigger();
        return trigger != null && isWebhookTriggerOffline(trigger);
    });

    private readonly injector = inject(Injector);
    private onChange: (v: WebhookTriggerWrite | null) => void = () => {};
    private onTouched: () => void = () => {};
    private onValidatorChange: () => void = () => {};

    ngOnInit(): void {
        this.applyProviderValidators((this.form.value.provider_type as WebhookProviderType | null) ?? null);
        this.form.controls.provider_type.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((pt) => {
            this.applyProviderValidators((pt as WebhookProviderType | null) ?? null);
        });
        // Only reachable for a new auth: an existing kind is locked in the template.
        this.form.controls.auth_kind.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            this.form.controls.auth_secret_id.setValue(null, { emitEvent: false });
        });
        // Only the user changes the mode with an event: a pick, even of the mode shown, replaces the stored one.
        this.form.controls.source_mode.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            this.keepsStoredSenders.set(false);
        });
        this.form.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            this.providerType.set((this.form.value.provider_type as WebhookProviderType | null) ?? null);
            this.pathValue.set(this.form.value.path ?? '');
            this.authKindValue.set((this.form.value.auth_kind as WebhookTriggerAuthKind | null) ?? null);
            this.authSecretIdValue.set(this.form.value.auth_secret_id ?? null);
            this.ngrokTokenSecretIdValue.set(this.form.value.ngrok_auth_token_secret_id ?? null);
            this.syncSenderSignals();
            this.isEnabledValue.set(this.form.getRawValue().is_enabled ?? true);
            if (this.mode() === 'new') this.emit();
        });
        // `form.events` fires on value, status AND touched changes — plain valueChanges misses
        // `markAllAsTouched`, so we subscribe to events for the issues-panel refresh.
        this.form.events.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            this.formTick.update((tick) => tick + 1);
        });
        this.service.changed$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            if (this.triggersLoaded()) this.loadTriggers();
        });
        this.secretsStorageService
            .getSecrets()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ error: () => {} });
    }

    private applyProviderValidators(pt: WebhookProviderType | null): void {
        const ngrokName = this.form.controls.ngrok_name;
        const ngrokToken = this.form.controls.ngrok_auth_token_secret_id;

        // A direct trigger has no settings of its own: only ngrok has required fields.
        if (pt === 'ngrok') {
            ngrokName.setValidators([Validators.required]);
            ngrokToken.setValidators([Validators.required]);
        } else {
            ngrokName.clearValidators();
            ngrokToken.clearValidators();
        }
        ngrokName.updateValueAndValidity({ emitEvent: false });
        ngrokToken.updateValueAndValidity({ emitEvent: false });
        this.onValidatorChange();
    }

    onExistingOpened(): void {
        if (!this.triggersLoaded()) this.loadTriggers();
    }

    onModeChanged(value: unknown): void {
        this.mode.set(value === 'existing' ? 'existing' : 'new');
        if (this.mode() === 'existing' && !this.triggersLoaded()) this.loadTriggers();
        this.onTouched();
        this.emit();
    }

    onExistingChanged(value: unknown): void {
        this.selectedExistingId.set(typeof value === 'number' ? value : null);
        this.onTouched();
        this.emit();
    }

    /**
     * What saving the field writes now: the picked trigger's id, or the draft built from the form, which carries a
     * setting only as the field decides to send it (`is_enabled` only when switched). Read this rather than the form
     * control's value to save: until the user changes something, the control still holds the stored trigger written
     * into the field, read-only fields and the loaded `is_enabled` included.
     */
    currentValue(): WebhookTriggerWrite | null {
        if (this.mode() === 'existing') return this.selectedExistingId();
        return this.buildNew();
    }

    scrollToIssue(issue: Issue): void {
        if (!issue.path) return;
        const element = this.host.nativeElement;
        const target = element.querySelector<HTMLElement>(`[formcontrolname="${CSS.escape(issue.path)}"]`);
        if (!target) return;
        scrollAndFocusControl(target);
    }

    /** Adds the preset and, once it is drawn, puts the focus on its remove button, which takes the button's place. */
    protected addTelegramPreset(): void {
        this.form.controls.has_telegram_preset.setValue(true);
        afterNextRender(() => this.removeTelegramButton()?.nativeElement.focus(), { injector: this.injector });
    }

    /**
     * Removes the preset and, once it is redrawn, puts the focus on the Add Telegram button that comes back; while that
     * button is disabled (the list is full), on the list's add button or last row instead.
     */
    protected removeTelegramPreset(): void {
        this.form.controls.has_telegram_preset.setValue(false);
        afterNextRender(
            () => {
                if (this.isSenderListFull()) this.senderList()?.focusAddButtonOrLastRow();
                else this.addTelegramButton()?.nativeElement.focus();
            },
            { injector: this.injector }
        );
    }

    private loadTriggers(): void {
        this.service
            .list()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (ts) => {
                    this.triggers.set(ts);
                    this.triggersLoaded.set(true);
                    if (this.mode() === 'existing') this.triggerResolved.emit(this.selectedExistingTrigger());
                },
                error: () => {},
            });
    }

    private emit(): void {
        const value = this.currentValue();
        this.onChange(value);
        this.triggerResolved.emit(this.resolvedModel(value));
        this.onValidatorChange();
    }

    private buildNew(): WebhookTriggerDraft | null {
        const v = this.form.getRawValue();
        const path = (v.path ?? '').trim();
        if (!path) return null;
        const provider = (v.provider_type as WebhookProviderType | null) ?? null;
        return {
            ...(this.editingId ? { id: this.editingId } : {}),
            path,
            provider_type: provider,
            ngrok_config:
                provider === 'ngrok'
                    ? {
                          name: v.ngrok_name ?? '',
                          auth_token_secret_id: v.ngrok_auth_token_secret_id ?? null,
                          domain: v.ngrok_domain || null,
                          region: (v.ngrok_region as 'us' | 'eu' | 'ap') || 'eu',
                      }
                    : null,
            ...this.buildAuthPayload(v.auth_kind as WebhookTriggerAuthKind | null, v.auth_secret_id ?? null),
            ...this.buildSourcePayload(),
            ...this.buildEnabledPayload(),
        };
    }

    /**
     * The switch's state, only where it is shown (`showOnlineSwitch`). A new trigger always sends it; an edited one
     * only while it differs from the loaded state: the trigger may have been switched since it was loaded, and sending
     * the loaded state back would undo that.
     */
    private buildEnabledPayload(): Pick<WebhookTriggerDraft, 'is_enabled'> {
        if (!this.showOnlineSwitch()) return {};
        const isEnabled = this.form.getRawValue().is_enabled ?? true;
        if (isEnabled === this.loadedIsEnabled) return {};
        return { is_enabled: isEnabled };
    }

    /**
     * Both sender fields, always together; the list is empty unless the mode is `list`. Neither while the stored mode
     * is kept (`keepsStoredSenders`).
     */
    private buildSourcePayload(): Pick<WebhookTriggerModel, 'source_mode' | 'allowed_source_cidrs'> {
        if (this.keepsStoredSenders()) return {};
        const sourceMode = this.sourceModeValue();
        if (sourceMode !== 'list') return { source_mode: sourceMode, allowed_source_cidrs: [] };
        return {
            source_mode: sourceMode,
            allowed_source_cidrs: [
                ...this.senderAddresses(),
                ...(this.hasTelegramPreset() ? [TELEGRAM_SOURCE_PRESET] : []),
            ],
        };
    }

    private syncSenderSignals(): void {
        const value = this.form.getRawValue();
        this.sourceModeValue.set(value.source_mode ?? 'any');
        this.senderAddresses.set(value.allowed_source_addresses ?? []);
        this.hasTelegramPreset.set(value.has_telegram_preset ?? false);
    }

    private buildAuthPayload(
        authKind: WebhookTriggerAuthKind | null,
        authSecretId: number | null
    ): Pick<WebhookTriggerModel, 'auth_kind' | 'auth_secret_id'> {
        if (!this.showAuth()) return {};
        const existing = this.existingAuth();

        // New trigger (nothing to preserve): include whatever the user picked.
        if (!existing) {
            if (authKind == null) return {};
            return {
                auth_kind: authKind,
                ...(authKind !== 'twilio' && authSecretId != null ? { auth_secret_id: authSecretId } : {}),
            };
        }

        // Existing auth: the kind is locked (never sent); send the secret only when it was replaced.
        // The current secret is pre-selected, so re-sending it unchanged would be a needless write.
        if (existing.kind !== 'twilio' && authSecretId != null && authSecretId !== (existing.secret_id ?? null)) {
            return { auth_secret_id: authSecretId };
        }
        return {};
    }

    /** A draft comes out with the state the form holds: the loaded one, or the one switched to; a new one is online. */
    private resolvedModel(value: WebhookTriggerWrite | null): WebhookTriggerModel | null {
        if (typeof value === 'number') return this.triggers().find((t) => t.id === value) ?? null;
        if (value == null) return null;
        return { ...value, is_enabled: this.form.getRawValue().is_enabled ?? true };
    }

    // --- ControlValueAccessor ---
    /** Loads an existing trigger's PK, a stored trigger to edit, or nothing (a new trigger). */
    writeValue(value: number | WebhookTriggerModel | null): void {
        if (typeof value === 'number') {
            this.mode.set('existing');
            this.selectedExistingId.set(value);
            this.editingId = undefined;
            this.loadedIsEnabled = null;
            if (!this.triggersLoaded()) this.loadTriggers();
            return;
        }
        if (value && typeof value === 'object') {
            this.mode.set('new');
            this.editingId = value.id;
            this.loadedIsEnabled = value.id != null ? value.is_enabled : null;
            const existingAuth = value.auth ?? null;
            this.existingAuth.set(existingAuth);
            const existingKind = existingAuth?.kind ?? null;
            // Only webhook/telegram carry a user-chosen secret; an older backend may omit secret_id (stays empty).
            const existingSecretId =
                existingKind === 'webhook' || existingKind === 'telegram' ? (existingAuth?.secret_id ?? null) : null;
            // emitEvent: false — loading the current auth must not trigger the auth_kind → secret reset.
            this.form.patchValue(
                {
                    path: value.path ?? '',
                    provider_type: value.provider_type ?? null,
                    ngrok_name: value.ngrok_config?.name ?? '',
                    ngrok_auth_token_secret_id: value.ngrok_config?.auth_token_secret_id ?? null,
                    ngrok_domain: value.ngrok_config?.domain ?? '',
                    ngrok_region: value.ngrok_config?.region ?? 'eu',
                    auth_kind: existingKind,
                    auth_secret_id: existingSecretId,
                    ...this.senderFormValue(value),
                    is_enabled: value.is_enabled,
                },
                { emitEvent: false }
            );
            this.syncSenderSignals();
            this.keepsStoredSenders.set(!isWebhookSourceMode(value.source_mode));
            this.isEnabledValue.set(value.is_enabled);
            this.providerType.set(value.provider_type ?? null);
            this.pathValue.set(value.path ?? '');
            this.authKindValue.set(existingKind);
            this.authSecretIdValue.set(existingSecretId);
            this.ngrokTokenSecretIdValue.set(value.ngrok_config?.auth_token_secret_id ?? null);
            this.existingNgrokTokenSecretId.set(value.ngrok_config?.auth_token_secret_id ?? null);
            this.hiddenNgrokToken.set(
                hiddenSecretOf(
                    value.ngrok_config?.auth_token_secret_id,
                    value.ngrok_config?.reference_names?.auth_token_secret_id
                )
            );
            this.hiddenAuthSecret.set(
                existingKind === 'webhook' || existingKind === 'telegram'
                    ? hiddenSecretOf(existingAuth?.secret_id, value.reference_names?.auth_secret_id)
                    : null
            );
            this.lockHiddenSecrets();
            this.applyProviderValidators(value.provider_type ?? null);
            return;
        }
        this.mode.set('new');
        this.editingId = undefined;
        this.loadedIsEnabled = null;
        this.existingAuth.set(null);
        this.form.reset(
            {
                provider_type: null,
                ngrok_region: 'eu',
                source_mode: 'any',
                allowed_source_addresses: [],
                has_telegram_preset: false,
                is_enabled: true,
            },
            { emitEvent: false }
        );
        this.syncSenderSignals();
        this.keepsStoredSenders.set(false);
        this.isEnabledValue.set(true);
        this.providerType.set(null);
        this.pathValue.set('');
        this.authKindValue.set(null);
        this.authSecretIdValue.set(null);
        this.ngrokTokenSecretIdValue.set(null);
        this.existingNgrokTokenSecretId.set(null);
        this.hiddenNgrokToken.set(null);
        this.hiddenAuthSecret.set(null);
        this.lockHiddenSecrets();
        this.applyProviderValidators(null);
    }

    /**
     * The stored senders as the form shows them: single addresses without their full-length prefix, the preset apart.
     * A mode the app does not write shows as Any sender, and is kept on save (`keepsStoredSenders`).
     */
    private senderFormValue(trigger: WebhookTriggerModel): {
        source_mode: WebhookSourceMode;
        allowed_source_addresses: string[];
        has_telegram_preset: boolean;
    } {
        const sourceMode: WebhookSourceMode = trigger.source_mode === 'list' ? 'list' : 'any';
        const entries = sourceMode === 'list' ? (trigger.allowed_source_cidrs ?? []) : [];
        return {
            source_mode: sourceMode,
            allowed_source_addresses: entries
                .filter((entry) => entry !== TELEGRAM_SOURCE_PRESET)
                .map(displayedSenderEntry),
            has_telegram_preset: entries.includes(TELEGRAM_SOURCE_PRESET),
        };
    }

    registerOnChange(fn: (v: WebhookTriggerWrite | null) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        this.disabled.set(isDisabled);
        isDisabled ? this.form.disable({ emitEvent: false }) : this.form.enable({ emitEvent: false });
        this.lockHiddenSecrets();
    }

    /**
     * Locks the ngrok token and the auth secret while each holds a secret the user can't see (`lockHiddenSecret`);
     * otherwise each follows the field's own enabled state.
     */
    private lockHiddenSecrets(): void {
        const { ngrok_auth_token_secret_id: ngrokToken, auth_secret_id: authSecret } = this.form.controls;
        if (!this.disabled()) {
            ngrokToken.enable({ emitEvent: false });
            authSecret.enable({ emitEvent: false });
        }
        lockHiddenSecret(ngrokToken, this.hiddenNgrokToken());
        lockHiddenSecret(authSecret, this.hiddenAuthSecret());
    }

    // --- Validator ---
    validate(): ValidationErrors | null {
        if (this.disabled()) return null;
        const value = this.currentValue();
        if (this.pathRequired() && value == null) return { required: true };
        if (this.mode() === 'new') {
            const path = (this.form.value.path ?? '').trim();
            if (path && !WEBHOOK_NAME_PATTERN.test(path)) return { pattern: true };
            // With no path and no path required, no trigger is made, so none of its settings can block a save.
            if (!this.pathRequired() && !path) return null;
            const provider = (this.form.value.provider_type as WebhookProviderType | null) ?? null;
            if (!provider) return { providerRequired: true };
            if (provider === 'ngrok') {
                if (!(this.form.value.ngrok_name ?? '').trim()) return { ngrokNameRequired: true };
                if (this.form.value.ngrok_auth_token_secret_id == null && !this.hiddenNgrokToken()) {
                    return { ngrokAuthTokenRequired: true };
                }
            }
            // An existing kind is pre-filled and locked, so an empty auth_kind means the trigger has no auth yet.
            if (this.showAuth() && !this.form.value.auth_kind) {
                return { authKindRequired: true };
            }
            if (this.sourceModeValue() === 'list') {
                if (this.isSenderListEmpty()) return { allowedSendersRequired: true };
                if (this.hasTooManySenderRows()) return { allowedSendersTooMany: true };
                if (this.form.controls.allowed_source_addresses.invalid) return { allowedSendersInvalid: true };
            }
        }
        return null;
    }

    registerOnValidatorChange(fn: () => void): void {
        this.onValidatorChange = fn;
    }
}
