import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    inject,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { AbstractControl, FormBuilder, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import {
    BinnedSecretNoteComponent,
    ButtonComponent,
    CustomInputComponent,
    ErrorBannerComponent,
    HintMessageComponent,
    Issue,
    IssuesPanelComponent,
    scrollAndFocusControl,
    SelectComponent,
    SelectItem,
    ToggleSwitchComponent,
    WebhookTriggerFieldComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import {
    isWebhookTriggerOffline,
    RealtimeChannel,
    TwilioChannel,
    WebhookTriggerModel,
    WebhookTriggerWrite,
} from '@shared/models';
import {
    RealtimeChannelService,
    SecretsStorageService,
    TwilioPhoneNumber,
    WebhookTriggerService,
} from '@shared/services';
import {
    extractHttpErrorMessage,
    hiddenSecretOf,
    isClientError,
    lockHiddenSecret,
    showTelegramRegistrationWarning,
    trackPickedSecrets,
} from '@shared/utils';
import { map, Observable, of, switchMap, tap } from 'rxjs';

import { ToastService } from '../../../../../services/notifications';
import { AgentDefinition } from '../../../../agent-definitions/models/agent-definition.model';
import { AgentDefinitionsApiService } from '../../../../agent-definitions/services/agent-definitions-api.service';
import { TWILIO_OFFLINE_TRIGGER_NOTE } from '../../../constants/twilio-offline-trigger-note.constant';

export interface AddEditChannelDialogData {
    channel: RealtimeChannel | null;
    action: 'create' | 'update';
}

@Component({
    selector: 'app-add-edit-channel-dialog',
    templateUrl: './add-edit-channel-dialog.component.html',
    styleUrls: ['./add-edit-channel-dialog.component.scss'],
    imports: [
        BinnedSecretNoteComponent,
        ReactiveFormsModule,
        CustomInputComponent,
        ErrorBannerComponent,
        IssuesPanelComponent,
        SelectComponent,
        ButtonComponent,
        WebhookTriggerFieldComponent,
        ToggleSwitchComponent,
        EnterSubmitDirective,
        HintMessageComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AddEditChannelDialogComponent implements OnInit {
    private fb = inject(FormBuilder);
    private dialogRef = inject(DialogRef);
    private channelService = inject(RealtimeChannelService);
    private agentDefinitionsApi = inject(AgentDefinitionsApiService);
    private webhookTriggerService = inject(WebhookTriggerService);
    private secretsStorageService = inject(SecretsStorageService);
    private toastService = inject(ToastService);
    private destroyRef = inject(DestroyRef);
    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

    /** The nested webhook field already exposes its own `issues()` and `scrollToIssue()`; we reuse them. */
    private readonly webhookField = viewChild(WebhookTriggerFieldComponent);

    data: AddEditChannelDialogData = inject(DIALOG_DATA);

    isSubmitting = signal(false);
    errorMessage = signal<string | null>(null);

    /** Re-runs the `issues` computation on every form event (value, status, touched). */
    private readonly formTick = signal(0);
    isIssuesPanelOpen = signal(false);

    private savedChannel = signal<RealtimeChannel | null>(this.data.channel);
    /** The trigger model resolved by the field (picked existing, or inline draft). */
    private resolvedTrigger = signal<WebhookTriggerModel | null>(this.data.channel?.twilio?.webhook_trigger ?? null);
    /**
     * While the trigger the field shows is switched off (the field marks it), what that does to the channel's calls;
     * `null` otherwise. Never for a new trigger drafted here: it starts online.
     */
    protected readonly offlineTriggerNote = computed<string | null>(() => {
        const trigger = this.resolvedTrigger();
        return trigger && isWebhookTriggerOffline(trigger) ? TWILIO_OFFLINE_TRIGGER_NOTE : null;
    });
    /** Id of a trigger we created during this dialog session, so retries update instead of duplicating. */
    private createdTriggerId = signal<number | null>(null);

    private agentDefinitions = signal<AgentDefinition[]>([]);
    private phoneNumbers = signal<TwilioPhoneNumber[]>([]);
    private phonesFetched = signal<boolean>(false);
    phoneNumbersLoading = signal<boolean>(false);
    phoneLoadError = signal<string | null>(null);

    agentDefinitionItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.agentDefinitions()
            .filter((d) => d.has_realtime_definition)
            .map((d) => ({ name: d.name, value: d.id })),
    ]);

    /** Secret ids picked in this form: a picked secret in the recycle bin keeps its option. */
    private readonly pickedSecretIds = signal<number[]>([]);
    secretItems = computed<SelectItem[]>(() => this.secretsStorageService.selectItems(this.pickedSecretIds()));
    /** The saved auth token secret the user can't see, by name: the backend keeps it while sent back null. */
    readonly hiddenAuthToken = hiddenSecretOf(
        this.data.channel?.twilio?.auth_token_secret_id,
        this.data.channel?.twilio?.reference_names?.auth_token_secret_id
    );

    phoneNumberItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.phoneNumbers().map((p) => ({
            name: p.friendly_name ? `${p.friendly_name} (${p.phone_number})` : p.phone_number,
            value: p.phone_number,
        })),
    ]);

    form!: FormGroup;

    ngOnInit(): void {
        const ch = this.data.channel;
        const tw = ch?.twilio;

        this.form = this.fb.group({
            name: [ch?.name ?? '', Validators.required],
            realtime_agent_definition: [ch?.realtime_agent_definition ?? null],
            is_enabled: [ch?.is_enabled ?? true],
            account_sid: [tw?.account_sid ?? '', Validators.required],
            auth_token_secret_id: [tw?.auth_token_secret_id ?? null, Validators.required],
            phone_number: [tw?.phone_number ?? ''],
            webhook_trigger: [(tw?.webhook_trigger?.id ?? null) as WebhookTriggerWrite | null],
        });
        lockHiddenSecret(this.form.controls['auth_token_secret_id'], this.hiddenAuthToken);
        trackPickedSecrets(this.form, ['auth_token_secret_id'], this.pickedSecretIds, this.destroyRef);
        this.syncPhoneNumberDisabledState();

        this.agentDefinitionsApi
            .getAgentDefinitions()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ next: (defs) => this.agentDefinitions.set(defs), error: () => {} });

        this.secretsStorageService
            .getSecrets()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ error: () => {} });

        this.form
            .get('account_sid')!
            .valueChanges.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => {
                this.resetPhoneNumbers();
                this.syncPhoneNumberDisabledState();
            });

        this.form
            .get('auth_token_secret_id')!
            .valueChanges.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => {
                this.resetPhoneNumbers();
                this.syncPhoneNumberDisabledState();
            });

        // `form.events` fires on value, status AND touched changes — subscribing to events (not
        // merge(valueChanges, statusChanges)) catches markAllAsTouched on an invalid submit too.
        this.form.events.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            this.formTick.update((tick) => tick + 1);
        });

        if (ch?.id && tw?.account_sid && tw?.auth_token_secret_id != null && tw?.phone_number) {
            this.fetchPhoneNumbers();
        }

        this.dialogRef.keydownEvents.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((event: KeyboardEvent) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                event.preventDefault();
                this.onSubmit();
            }
            // disableClose keeps a stray backdrop click from losing the form; Escape is asked for, so it cancels.
            // A dropdown that closed on this Escape has taken it.
            if (event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented) {
                event.preventDefault();
                this.onCancel();
            }
        });
    }

    onTriggerResolved(trigger: WebhookTriggerModel | null): void {
        this.resolvedTrigger.set(trigger);
    }

    onSubmit(): void {
        if (this.form.invalid) {
            this.form.markAllAsTouched();
            return;
        }
        this.isSubmitting.set(true);
        this.errorMessage.set(null);

        const v = this.form.value;
        // Raw: a locked hidden token is sent back as null, which keeps it.
        const authTokenSecretId: number | null = this.form.getRawValue().auth_token_secret_id;
        const saved = this.savedChannel();

        if (!saved) {
            this.channelService
                .createChannel({
                    name: v.name,
                    channel_type: 'twilio',
                    realtime_agent_definition: v.realtime_agent_definition ?? null,
                    is_enabled: v.is_enabled,
                })
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe({
                    next: (channel) => {
                        this.savedChannel.set(channel);
                        this.channelService.channelsChanged$.next();
                        this.saveTwilioChannel(
                            channel.id,
                            channel.token,
                            v.account_sid,
                            authTokenSecretId,
                            v.phone_number,
                            channel.twilio ?? null
                        );
                    },
                    error: (err: HttpErrorResponse) => {
                        this.errorMessage.set(this.saveErrorMessage(err, 'Failed to create channel.'));
                        this.isSubmitting.set(false);
                    },
                });
        } else {
            this.channelService
                .updateChannel({
                    id: saved.id,
                    name: v.name,
                    realtime_agent_definition: v.realtime_agent_definition ?? null,
                    is_enabled: v.is_enabled,
                })
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe({
                    next: () => {
                        this.savedChannel.set({
                            ...saved,
                            name: v.name,
                            realtime_agent_definition: v.realtime_agent_definition ?? null,
                            is_enabled: v.is_enabled,
                        });
                        this.channelService.channelsChanged$.next();
                        this.saveTwilioChannel(
                            saved.id,
                            saved.token,
                            v.account_sid,
                            authTokenSecretId,
                            v.phone_number,
                            saved.twilio ?? null
                        );
                    },
                    error: (err: HttpErrorResponse) => {
                        this.errorMessage.set(this.saveErrorMessage(err, 'Failed to update channel.'));
                        this.isSubmitting.set(false);
                    },
                });
        }
    }

    private saveTwilioChannel(
        channelId: number,
        channelToken: string,
        accountSid: string,
        authTokenSecretId: number | null,
        phoneNumber: string,
        existingTwilio: TwilioChannel | null
    ): void {
        const hasTwilioData = accountSid || authTokenSecretId != null || phoneNumber;

        if (!hasTwilioData) {
            this.dialogRef.close(true);
            return;
        }

        const currentTwilio = this.savedChannel()?.twilio ?? existingTwilio;

        // Resolve the webhook trigger first (write = int PK on TwilioChannel), then attach its id.
        this.resolveWebhookTrigger()
            .pipe(
                switchMap((trigger) => {
                    if (trigger?.id) {
                        this.createdTriggerId.set(trigger.id);
                        this.resolvedTrigger.set(trigger);
                    }
                    const webhookTriggerId = trigger?.id ?? null;
                    const obs = currentTwilio
                        ? this.channelService.updateTwilioChannel({
                              channel: currentTwilio.channel,
                              account_sid: accountSid,
                              auth_token_secret_id: authTokenSecretId,
                              phone_number: phoneNumber || null,
                              webhook_trigger: webhookTriggerId,
                          })
                        : this.channelService.createTwilioChannel({
                              channel: channelId,
                              account_sid: accountSid,
                              auth_token_secret_id: authTokenSecretId,
                              phone_number: phoneNumber || null,
                              webhook_trigger: webhookTriggerId,
                          });
                    return obs.pipe(switchMap((twilio) => of({ twilio, trigger })));
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: ({ twilio, trigger }) => {
                    const cur = this.savedChannel();
                    if (cur) this.savedChannel.set({ ...cur, twilio });
                    this.channelService.channelsChanged$.next();
                    this.configureWebhookAndClose(channelToken, twilio, trigger);
                },
                error: (err: HttpErrorResponse) => {
                    this.errorMessage.set(
                        this.saveErrorMessage(err, 'Channel saved but Twilio settings failed to save.')
                    );
                    this.isSubmitting.set(false);
                },
            });
    }

    /**
     * Resolve the chosen webhook trigger to a persisted model:
     * - `null` → no webhook trigger.
     * - `number` → existing trigger referenced by id (already loaded by the field, else fetch).
     * - object → inline create/update.
     */
    private resolveWebhookTrigger(): Observable<WebhookTriggerModel | null> {
        const value = this.form.value.webhook_trigger as WebhookTriggerWrite | null;
        if (value == null) return of(null);
        if (typeof value === 'number') {
            const resolved = this.resolvedTrigger();
            return resolved && resolved.id === value ? of(resolved) : this.webhookTriggerService.getById(value);
        }
        const existingId = value.id ?? this.createdTriggerId();
        return existingId
            ? this.webhookTriggerService
                  .update(existingId, { ...value, id: existingId })
                  .pipe(tap((saved) => showTelegramRegistrationWarning(this.toastService, saved)))
            : this.webhookTriggerService.create(value);
    }

    /** Points the saved number's Twilio webhook at the channel; `twilio` is the row as the server saved it. */
    private configureWebhookAndClose(
        channelToken: string,
        twilio: TwilioChannel,
        trigger: WebhookTriggerModel | null
    ): void {
        const phoneNumber = twilio.phone_number;
        if (!phoneNumber || !trigger) {
            this.dialogRef.close(true);
            return;
        }

        this.resolvePhoneSid(twilio, phoneNumber)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (phoneSid) =>
                    phoneSid
                        ? this.configureWebhook(phoneSid, channelToken)
                        : this.showSaveError(
                              `Channel saved but ${phoneNumber} is not a number on this Twilio account, ` +
                                  'so its webhook was not configured.'
                          ),
                error: (err: HttpErrorResponse) =>
                    this.showSaveError(
                        this.saveErrorMessage(
                            err,
                            'Channel saved but the Twilio phone numbers failed to load, so the webhook was not configured.'
                        )
                    ),
            });
    }

    /**
     * The Twilio sid of the picked number. The list loaded for the select has it, unless the save outran that
     * lookup (an edited channel loads it on open) or the lookup failed — then the saved account's numbers are
     * asked for again.
     */
    private resolvePhoneSid(twilio: TwilioChannel, phoneNumber: string): Observable<string | null> {
        const loadedSid = this.findPhoneSid(phoneNumber);
        if (loadedSid) return of(loadedSid);
        // The form requires the auth token, so a saved row always has one; without it there is nothing to ask.
        if (twilio.auth_token_secret_id == null) return of(null);

        return this.channelService.getPhoneNumbersForChannel(twilio.account_sid, twilio.auth_token_secret_id).pipe(
            tap((phones) => {
                this.phoneNumbers.set(phones);
                this.phonesFetched.set(true);
                this.phoneLoadError.set(null);
            }),
            map(() => this.findPhoneSid(phoneNumber))
        );
    }

    private findPhoneSid(phoneNumber: string): string | null {
        return this.phoneNumbers().find((phone) => phone.phone_number === phoneNumber)?.sid ?? null;
    }

    private configureWebhook(phoneSid: string, channelToken: string): void {
        this.channelService
            .configureWebhook(phoneSid, channelToken)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => this.dialogRef.close(true),
                error: (err: HttpErrorResponse) =>
                    this.showSaveError(
                        this.saveErrorMessage(
                            err,
                            'Channel saved but webhook configuration on Twilio failed. Check that its webhook URL is reachable.'
                        )
                    ),
            });
    }

    private showSaveError(message: string): void {
        this.errorMessage.set(message);
        this.isSubmitting.set(false);
    }

    /** The server's words for a refusal of what was sent (4xx); the step's own message for anything else. */
    private saveErrorMessage(err: HttpErrorResponse, fallback: string): string {
        return isClientError(err) ? extractHttpErrorMessage(err, fallback) : fallback;
    }

    onPhoneSelectOpened(): void {
        if (this.phoneNumberSelectDisabled()) return;
        if (this.phoneNumbersLoading() || this.phonesFetched()) return;

        this.fetchPhoneNumbers();
    }

    /** Phone number lookup requires an already-saved channel (the TwilioChannel row must exist server-side). */
    phoneNumberSelectDisabled(): boolean {
        const sid = this.form?.get('account_sid')?.value;
        const secretId = this.form?.get('auth_token_secret_id')?.value;
        // A hidden token is still the channel's: the stored phone number stays editable, so it is sent back.
        return !sid || (!secretId && !this.hiddenAuthToken);
    }

    private syncPhoneNumberDisabledState(): void {
        const control = this.form.get('phone_number');
        if (!control) return;
        if (this.phoneNumberSelectDisabled()) {
            control.disable({ emitEvent: false });
        } else {
            control.enable({ emitEvent: false });
        }
    }

    private resetPhoneNumbers(): void {
        this.phoneNumbers.set([]);
        this.phonesFetched.set(false);
        this.phoneLoadError.set(null);
        this.form.get('phone_number')?.setValue(null, { emitEvent: false });
    }

    private fetchPhoneNumbers(): void {
        const accountSid = this.form.value.account_sid;
        const authTokenSecretId = this.form.value.auth_token_secret_id;

        if (!accountSid || !authTokenSecretId) {
            this.phoneLoadError.set('Missing Twilio credentials.');
            return;
        }

        this.phoneNumbersLoading.set(true);
        this.phoneLoadError.set(null);

        this.channelService
            .getPhoneNumbersForChannel(accountSid, authTokenSecretId)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (phones) => {
                    this.phoneNumbers.set(phones);
                    this.phonesFetched.set(true);
                    this.phoneNumbersLoading.set(false);
                },
                error: (err: HttpErrorResponse) => {
                    this.phonesFetched.set(true);
                    this.phoneLoadError.set(extractHttpErrorMessage(err));
                    this.phoneNumbersLoading.set(false);
                },
            });
    }

    onCancel(): void {
        this.dialogRef.close(null);
    }

    readonly issues = computed<Issue[]>(() => {
        this.formTick();
        const out: Issue[] = [];
        const addFirst = (name: 'name' | 'account_sid' | 'auth_token_secret_id'): void => {
            const control: AbstractControl | null = this.form?.get(name) ?? null;
            if (!control || !control.invalid || !control.errors) return;
            const key = Object.keys(control.errors)[0];
            if (!key) return;
            out.push({
                id: `error:${name}:${key}`,
                type: 'error',
                label: CONTROL_LABELS[name],
                title: ERROR_MESSAGES[key] ?? `${key} is invalid.`,
                path: name,
            });
        };

        addFirst('name');
        addFirst('account_sid');
        addFirst('auth_token_secret_id');

        for (const nested of this.webhookField()?.issues() ?? []) {
            out.push({ ...nested, id: `webhook:${nested.id}` });
        }
        return out;
    });

    scrollToIssue(issue: Issue): void {
        if (issue.id.startsWith('webhook:')) {
            this.webhookField()?.scrollToIssue(issue);
            return;
        }
        if (!issue.path) return;
        const target = this.host.nativeElement.querySelector<HTMLElement>(
            `[formcontrolname="${CSS.escape(issue.path)}"]`
        );
        if (!target) return;
        scrollAndFocusControl(target);
    }

    toggleIssuesPanel(): void {
        this.isIssuesPanelOpen.update((open) => !open);
    }

    closeIssuesPanel(): void {
        this.isIssuesPanelOpen.set(false);
    }

    onScrollToIssue(issue: Issue): void {
        this.scrollToIssue(issue);
    }
}

/** The label the issues panel shows for each form control, matching each field's own visible label. */
const CONTROL_LABELS: Record<string, string> = {
    name: 'Channel Name',
    account_sid: 'Account SID',
    auth_token_secret_id: 'Auth Token',
};

const ERROR_MESSAGES: Record<string, string> = {
    required: 'This field is required.',
};
