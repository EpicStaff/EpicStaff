import { OverlayContainer } from '@angular/cdk/overlay';
import { Component, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { Secret, WebhookTriggerAuth, WebhookTriggerModel, WebhookTriggerWrite } from '@shared/models';
import { SecretsStorageService, WebhookTriggerService } from '@shared/services';
import { of, Subject } from 'rxjs';

import { WebhookTriggerFieldComponent } from './webhook-trigger-field.component';

const BOT_SECRET = { id: 7, name: 'Bot secret', tail: 'eqwe' } as Secret;
const OTHER_SECRET = { id: 8, name: 'Other secret', tail: 'zzzz' } as Secret;
/** TELEGRAM_TRIGGER's ngrok token (id 5), in the recycle bin. */
const BINNED_TOKEN = { id: 5, name: 'Old tunnel token' };

const TELEGRAM_TRIGGER: WebhookTriggerModel = {
    id: 3,
    path: 'telegram-bot',
    provider_type: 'ngrok',
    ngrok_config: { name: 'bot-tunnel', auth_token_secret_id: 5, domain: null, region: 'eu' },
    auth: { kind: 'telegram', secret_tail: 'eqwe', secret_id: BOT_SECRET.id },
    is_enabled: true,
};

const NEW_TRIGGER: WebhookTriggerModel = { ...TELEGRAM_TRIGGER, id: undefined, auth: undefined };

/** A direct trigger as the API returns it: no settings of its own, and its live URL known at once. */
const DIRECT_TRIGGER: WebhookTriggerModel = {
    id: 4,
    path: 'invoices',
    provider_type: 'direct',
    ngrok_config: null,
    live_url: 'https://epicstaff.example.com/webhooks/invoices',
    auth: { kind: 'webhook', secret_tail: 'zzzz', secret_id: OTHER_SECRET.id },
    is_enabled: true,
};

@Component({
    template: `<app-webhook-trigger-field
        [formControl]="control"
        [allowPickExisting]="false"
        [showAuth]="showAuth"
        [readonly]="readonly"
        [pathRequired]="pathRequired"
    />`,
    imports: [ReactiveFormsModule, WebhookTriggerFieldComponent],
})
class HostComponent {
    readonly control = new FormControl<WebhookTriggerWrite | null>(null);
    showAuth = true;
    readonly = false;
    pathRequired = true;
}

interface RenderOptions {
    secrets?: Secret[];
    showAuth?: boolean;
    readonly?: boolean;
    pathRequired?: boolean;
}

function withAuth(auth: WebhookTriggerAuth | null): WebhookTriggerModel {
    return { ...TELEGRAM_TRIGGER, auth };
}

function render(trigger: WebhookTriggerModel | null, options: RenderOptions = {}) {
    const secrets: WritableSignal<Secret[]> = signal(options.secrets ?? [BOT_SECRET, OTHER_SECRET]);
    TestBed.configureTestingModule({
        providers: [
            { provide: WebhookTriggerService, useValue: { list: () => of([]), changed$: new Subject<void>() } },
            {
                provide: SecretsStorageService,
                useValue: {
                    secrets,
                    getSecrets: () => of(secrets()),
                    maskTail: (tail: string) => `••••${tail}`,
                    // Like the real storage: live secrets, plus the selected binned one.
                    selectItems: (selected: number | null) => [
                        ...secrets().map((secret) => ({
                            name: secret.name,
                            value: secret.id,
                            tip: `••••${secret.tail}`,
                        })),
                        ...(selected === BINNED_TOKEN.id
                            ? [{ name: `${BINNED_TOKEN.name} (in the recycle bin)`, value: BINNED_TOKEN.id }]
                            : []),
                    ],
                    isBinned: (id: number) => id === BINNED_TOKEN.id,
                },
            },
        ],
    });
    const fixture = TestBed.createComponent(HostComponent);
    fixture.componentInstance.showAuth = options.showAuth ?? true;
    fixture.componentInstance.readonly = options.readonly ?? false;
    fixture.componentInstance.pathRequired = options.pathRequired ?? true;
    fixture.componentInstance.control.setValue(trigger);
    fixture.detectChanges();
    const field = fixture.debugElement.query(By.directive(WebhookTriggerFieldComponent))
        .componentInstance as WebhookTriggerFieldComponent;
    return { fixture, field, control: fixture.componentInstance.control, secrets };
}

function selectButton(fixture: ComponentFixture<HostComponent>, controlName: string): HTMLButtonElement | null {
    fixture.detectChanges();
    return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
        `app-select[formcontrolname="${controlName}"] .selector__btn`
    );
}

function selectButtonText(fixture: ComponentFixture<HostComponent>, controlName: string): string | null {
    return selectButton(fixture, controlName)?.textContent?.trim() ?? null;
}

/** Opens a select's dropdown, as a click on it does, and returns its options. */
function openOptions(fixture: ComponentFixture<HostComponent>, controlName: string): HTMLButtonElement[] {
    selectButton(fixture, controlName)!.click();
    fixture.detectChanges();
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    return Array.from(overlay.querySelectorAll<HTMLButtonElement>('.selector__option'));
}

function optionName(option: HTMLElement): string {
    return option.querySelector('.selector__text')?.textContent?.trim() ?? '';
}

/** The options a select offers; the dropdown is closed again afterwards. */
function optionNames(fixture: ComponentFixture<HostComponent>, controlName: string): string[] {
    const names = openOptions(fixture, controlName).map(optionName);
    selectButton(fixture, controlName)!.click();
    fixture.detectChanges();
    return names;
}

/** Picks an option of a select the way a user does: open it, click the option. */
function pickOption(fixture: ComponentFixture<HostComponent>, controlName: string, name: string): void {
    const option = openOptions(fixture, controlName).find((candidate) => optionName(candidate) === name);
    option!.click();
    fixture.detectChanges();
}

function text(fixture: ComponentFixture<HostComponent>, selector: string): string {
    fixture.detectChanges();
    return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll(selector))
        .map((element) => element.textContent?.replace(/\s+/g, ' ').trim() ?? '')
        .join(' | ');
}

/** The plain-text value a read-only input or select shows for a form control. */
function readonlyText(fixture: ComponentFixture<HostComponent>, controlName: string): string | null {
    fixture.detectChanges();
    const value = (fixture.nativeElement as HTMLElement).querySelector(
        `[formcontrolname="${controlName}"] .readonly-value, [formcontrolname="${controlName}"] .selector__readonly-value`
    );
    return value?.textContent?.trim() ?? null;
}

/** Types a path as a user does. */
function typePath(fixture: ComponentFixture<HostComponent>, path: string): void {
    fixture.detectChanges();
    const input = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
        '[formcontrolname="path"] input'
    )!;
    input.value = path;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

function emittedTrigger(control: FormControl<WebhookTriggerWrite | null>): WebhookTriggerModel {
    return control.value as WebhookTriggerModel;
}

/** jsdom has no ResizeObserver, which the overflow tooltips rendered here (as in app-select) need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('WebhookTriggerFieldComponent', () => {
    it('names a binned tunnel token, with the note, though the trigger was loaded without events', () => {
        const { fixture } = render(TELEGRAM_TRIGGER);

        expect(selectButtonText(fixture, 'ngrok_auth_token_secret_id')).toBe('Old tunnel token (in the recycle bin)');
        expect(text(fixture, '.binned-secret-note')).toContain('This secret is in the recycle bin');
    });

    it('still names the tunnel token as the current secret when it is missing from the secrets list', () => {
        const { fixture } = render({
            ...TELEGRAM_TRIGGER,
            ngrok_config: { name: 'bot-tunnel', auth_token_secret_id: 42, domain: null, region: 'eu' },
        });

        expect(selectButtonText(fixture, 'ngrok_auth_token_secret_id')).toBe('Current secret');
    });

    it('never offers the binned tunnel token as an auth secret', () => {
        const { field } = render(TELEGRAM_TRIGGER);

        expect(field['authSecretItems']().map((item) => item.value)).not.toContain(BINNED_TOKEN.id);
    });

    describe('existing telegram trigger', () => {
        it('pre-selects both the auth kind and the current secret', () => {
            const { fixture, field, control } = render(TELEGRAM_TRIGGER);

            expect(field.form.controls.auth_kind.value).toBe('telegram');
            expect(field.form.controls.auth_secret_id.value).toBe(BOT_SECRET.id);
            expect(selectButtonText(fixture, 'auth_kind')).toBe('Telegram Node');
            expect(selectButtonText(fixture, 'auth_secret_id')).toBe('Bot secret');
            expect(text(fixture, '.wt-hint')).toContain(
                'Current secret: ****eqwe (its value is never shown). Choose a different secret only to replace it.'
            );
            expect(control.valid).toBe(true);
        });

        it('locks the auth strategy while keeping its value in the form', () => {
            const { fixture, field } = render(TELEGRAM_TRIGGER);

            expect(selectButton(fixture, 'auth_kind')?.disabled).toBe(true);
            expect(field.form.controls.auth_kind.enabled).toBe(true);
            expect(field.form.value.auth_kind).toBe('telegram');
            expect(text(fixture, '.wt-hint')).toContain('The auth strategy of an existing trigger cannot be changed.');
        });

        it('sends neither auth_kind nor auth_secret_id when the auth fields are left untouched', () => {
            const { field, control } = render(TELEGRAM_TRIGGER);

            field.form.controls.path.setValue('telegram-bot-renamed');

            const payload = emittedTrigger(control);
            expect(payload.path).toBe('telegram-bot-renamed');
            expect('auth_kind' in payload).toBe(false);
            expect('auth_secret_id' in payload).toBe(false);
        });

        it('never sends auth_kind, even if the control value is changed programmatically', () => {
            const { field, control } = render(TELEGRAM_TRIGGER);

            field.form.controls.auth_kind.setValue('webhook');

            expect('auth_kind' in emittedTrigger(control)).toBe(false);
        });

        it('does not re-send the pre-selected secret when it is chosen again', () => {
            const { field, control } = render(TELEGRAM_TRIGGER);

            field.form.controls.auth_secret_id.setValue(BOT_SECRET.id);

            expect('auth_secret_id' in emittedTrigger(control)).toBe(false);
        });

        it('sends only auth_secret_id when a different secret is chosen', () => {
            const { field, control } = render(TELEGRAM_TRIGGER);

            field.form.controls.auth_secret_id.setValue(OTHER_SECRET.id);

            const payload = emittedTrigger(control);
            expect(payload.auth_secret_id).toBe(OTHER_SECRET.id);
            expect('auth_kind' in payload).toBe(false);
        });

        it('still renders the current secret when it is missing from the secrets list', () => {
            const { fixture, field, control } = render(
                withAuth({ kind: 'telegram', secret_tail: 'eqwe', secret_id: 99 })
            );

            expect(field.form.controls.auth_secret_id.value).toBe(99);
            expect(selectButtonText(fixture, 'auth_secret_id')).toBe('Current secret (****eqwe)');
            expect(text(fixture, '.wt-hint')).toContain('Current secret: ****eqwe');

            field.form.controls.path.setValue('telegram-bot-renamed');
            expect('auth_secret_id' in emittedTrigger(control)).toBe(false);
        });

        it('switches to the real secret name once the secrets list arrives after writeValue', () => {
            const { fixture, field, secrets } = render(TELEGRAM_TRIGGER, { secrets: [] });

            expect(selectButtonText(fixture, 'auth_secret_id')).toBe('Current secret (****eqwe)');

            secrets.set([BOT_SECRET, OTHER_SECRET]);

            expect(selectButtonText(fixture, 'auth_secret_id')).toBe('Bot secret');
            expect(field.form.controls.auth_secret_id.value).toBe(BOT_SECRET.id);
        });

        it('leaves the secret empty when secret_id is null and keeps it on save', () => {
            const { fixture, field, control } = render(
                withAuth({ kind: 'telegram', secret_tail: 'eqwe', secret_id: null })
            );

            expect(field.form.controls.auth_kind.value).toBe('telegram');
            expect(field.form.controls.auth_secret_id.value).toBeNull();
            expect(selectButtonText(fixture, 'auth_secret_id')).toBe('Keep current secret (****eqwe)');
            expect(text(fixture, '.wt-hint')).toContain('Leave Auth Secret empty to keep it');

            field.form.controls.path.setValue('telegram-bot-renamed');
            const payload = emittedTrigger(control);
            expect('auth_kind' in payload).toBe(false);
            expect('auth_secret_id' in payload).toBe(false);
        });

        it('treats a missing secret_id (older backend) like null', () => {
            const legacyAuth = { kind: 'telegram', secret_tail: 'eqwe' } as WebhookTriggerAuth;
            const { field } = render(withAuth(legacyAuth));

            expect(field.form.controls.auth_kind.value).toBe('telegram');
            expect(field.form.controls.auth_secret_id.value).toBeNull();
        });

        it('keeps its auth strategy and stays valid when the provider is switched to Direct', () => {
            const { fixture, control } = render(TELEGRAM_TRIGGER);

            pickOption(fixture, 'provider_type', 'Direct');

            expect(selectButtonText(fixture, 'auth_kind')).toBe('Telegram Node');
            expect(control.valid).toBe(true);
            const payload = emittedTrigger(control);
            expect(payload.provider_type).toBe('direct');
            expect(payload.ngrok_config).toBeNull();
        });
    });

    describe('provider', () => {
        it('offers Ngrok and Direct', () => {
            const { fixture } = render(NEW_TRIGGER);

            expect(optionNames(fixture, 'provider_type')).toEqual(['Ngrok', 'Direct']);
        });

        it('asks for no tunnel settings on Direct and says it is reached on the server address', () => {
            const { fixture } = render(NEW_TRIGGER);

            pickOption(fixture, 'provider_type', 'Direct');

            expect((fixture.nativeElement as HTMLElement).querySelector('[formcontrolname="ngrok_name"]')).toBeNull();
            expect(selectButton(fixture, 'ngrok_auth_token_secret_id')).toBeNull();
            expect(text(fixture, '.wt-hint')).toBe(
                "Requests reach this trigger on this server's public address. No tunnel is needed."
            );
        });

        it('does not show the Direct note for an ngrok trigger', () => {
            const { fixture } = render(NEW_TRIGGER);

            expect(text(fixture, '.wt-hint')).not.toContain('No tunnel is needed.');
        });

        it('requires the tunnel name again when switched from Direct back to Ngrok', () => {
            const { fixture, control } = render(DIRECT_TRIGGER);
            expect(control.valid).toBe(true);

            pickOption(fixture, 'provider_type', 'Ngrok');

            expect(control.errors).toEqual({ ngrokNameRequired: true });
        });

        it('offers every auth strategy on a new direct trigger and keeps the chosen one', () => {
            const { fixture, control } = render(NEW_TRIGGER);
            pickOption(fixture, 'provider_type', 'Direct');

            expect(optionNames(fixture, 'auth_kind')).toEqual(['Webhook Node', 'Telegram Node', 'Twilio']);
            pickOption(fixture, 'auth_kind', 'Telegram Node');

            expect(emittedTrigger(control).auth_kind).toBe('telegram');
            expect(control.valid).toBe(true);
        });
    });

    it('does not pre-select a secret or show the secret select for an existing twilio trigger', () => {
        const { fixture, field, control } = render(withAuth({ kind: 'twilio', secret_tail: 'tttt', secret_id: 4 }));

        expect(field.form.controls.auth_kind.value).toBe('twilio');
        expect(field.form.controls.auth_secret_id.value).toBeNull();
        expect(selectButtonText(fixture, 'auth_secret_id')).toBeNull();
        expect(control.valid).toBe(true);
    });

    describe('trigger without auth', () => {
        it('leaves the auth strategy empty, editable and required', () => {
            const { fixture, field, control } = render(withAuth(null));

            expect(field.form.controls.auth_kind.value).toBeNull();
            expect(selectButtonText(fixture, 'auth_kind')).toBe('Select option');
            expect(selectButton(fixture, 'auth_kind')?.disabled).toBe(false);
            expect(selectButtonText(fixture, 'auth_secret_id')).toBeNull();
            expect(control.errors).toEqual({ authKindRequired: true });
        });

        it('sends the chosen kind and secret for a new auth', () => {
            const { field, control } = render(NEW_TRIGGER);

            field.form.controls.auth_kind.setValue('telegram');
            field.form.controls.auth_secret_id.setValue(BOT_SECRET.id);

            const payload = emittedTrigger(control);
            expect(payload.auth_kind).toBe('telegram');
            expect(payload.auth_secret_id).toBe(BOT_SECRET.id);
        });
    });

    describe('read-only', () => {
        it.each<[string, string]>([
            ['path', 'telegram-bot'],
            ['provider_type', 'Ngrok'],
            ['ngrok_name', 'bot-tunnel'],
            ['ngrok_auth_token_secret_id', 'Old tunnel token (in the recycle bin)'],
            ['ngrok_domain', '—'],
            ['ngrok_region', 'Europe (eu)'],
            ['auth_kind', 'Telegram Node'],
            ['auth_secret_id', 'Bot secret'],
        ])('shows %s as plain text', (controlName, value) => {
            const { fixture } = render(TELEGRAM_TRIGGER, { readonly: true });

            expect(readonlyText(fixture, controlName)).toBe(value);
            expect(selectButton(fixture, controlName)).toBeNull();
        });

        it('shows a direct trigger as Direct, with no tunnel fields', () => {
            const { fixture } = render(DIRECT_TRIGGER, { readonly: true });

            expect(readonlyText(fixture, 'provider_type')).toBe('Direct');
            expect((fixture.nativeElement as HTMLElement).querySelector('[formcontrolname^="ngrok_"]')).toBeNull();
        });

        it('leaves no input to type into, only the help buttons that explain the fields', () => {
            const { fixture } = render(TELEGRAM_TRIGGER, { readonly: true });
            const controls = Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll('input, button')
            ).filter((control) => !control.closest('app-help-tooltip'));

            expect(controls).toHaveLength(0);
        });

        it('states the current secret without inviting a change', () => {
            const { fixture } = render(TELEGRAM_TRIGGER, { readonly: true });

            expect(text(fixture, '.wt-hint')).toBe('Current secret: ****eqwe (its value is never shown).');
            expect(text(fixture, '.binned-secret-note')).toBe(
                "This secret is in the recycle bin, so it can't be used."
            );
        });

        it('states that no secret is set without inviting one', () => {
            const { fixture } = render(withAuth({ kind: 'telegram', secret_tail: null, secret_id: null }), {
                readonly: true,
            });

            expect(text(fixture, '.wt-hint')).toBe('No secret is set for this trigger yet.');
        });

        it('still names both current secrets when the secrets list is unavailable', () => {
            const { fixture } = render(
                {
                    ...TELEGRAM_TRIGGER,
                    ngrok_config: { name: 'bot-tunnel', auth_token_secret_id: 42, domain: null, region: 'eu' },
                },
                { secrets: [], readonly: true }
            );

            expect(readonlyText(fixture, 'ngrok_auth_token_secret_id')).toBe('Current secret');
            expect(readonlyText(fixture, 'auth_secret_id')).toBe('Current secret (****eqwe)');
        });
    });

    describe('showAuth = false (Twilio channel dialog)', () => {
        it('renders no auth fields and sends no auth keys for an existing trigger', () => {
            const { fixture, field, control } = render(TELEGRAM_TRIGGER, { showAuth: false });

            expect(selectButton(fixture, 'auth_kind')).toBeNull();
            expect(text(fixture, '.wt-hint')).toBe('');

            field.form.controls.path.setValue('telegram-bot-renamed');
            const payload = emittedTrigger(control);
            expect('auth_kind' in payload).toBe(false);
            expect('auth_secret_id' in payload).toBe(false);
            expect(control.valid).toBe(true);
        });

        it('offers Direct and accepts it, which a Twilio channel may use', () => {
            const { fixture, control } = render(TELEGRAM_TRIGGER, { showAuth: false });

            pickOption(fixture, 'provider_type', 'Direct');

            expect(control.valid).toBe(true);
            expect(emittedTrigger(control).provider_type).toBe('direct');
        });

        it('does not require an auth kind for a trigger without auth', () => {
            const { control } = render(NEW_TRIGGER, { showAuth: false });

            expect(control.valid).toBe(true);
        });
    });

    describe('when no path is required and none is typed, so no trigger is made', () => {
        it('does not block saving on the empty ngrok settings, and asks for them once a path is typed', () => {
            const { fixture, control } = render(null, { pathRequired: false, showAuth: false });

            pickOption(fixture, 'provider_type', 'Ngrok');

            expect(control.valid).toBe(true);
            expect(control.value).toBeNull();

            typePath(fixture, 'calls');

            expect(control.errors).toEqual({ ngrokNameRequired: true });
        });

        it('does not block saving on an empty auth strategy, and asks for it once a path is typed', () => {
            const { fixture, control } = render(null, { pathRequired: false });

            expect(control.valid).toBe(true);

            typePath(fixture, 'calls');
            pickOption(fixture, 'provider_type', 'Direct');

            expect(control.errors).toEqual({ authKindRequired: true });
        });
    });
});

@Component({
    template: `<app-webhook-trigger-field [formControl]="control" />`,
    imports: [ReactiveFormsModule, WebhookTriggerFieldComponent],
})
class PickExistingHostComponent {
    readonly control = new FormControl<WebhookTriggerWrite | null>(null);
}

describe('WebhookTriggerFieldComponent with an existing trigger picked', () => {
    const OLD_URL = 'https://epicstaff.example.com/webhooks/invoices';

    function renderPicked(trigger: WebhookTriggerModel): ComponentFixture<PickExistingHostComponent> {
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: WebhookTriggerService,
                    useValue: { list: () => of([trigger]), changed$: new Subject<void>() },
                },
                {
                    provide: SecretsStorageService,
                    useValue: { secrets: signal([]), getSecrets: () => of([]), selectItems: () => [] },
                },
            ],
        });
        const fixture = TestBed.createComponent(PickExistingHostComponent);
        fixture.componentInstance.control.setValue(trigger.id!);
        fixture.detectChanges();
        return fixture;
    }

    it('shows the old URL the trigger still answers on, under its live URL, with no Stop button', () => {
        const fixture = renderPicked({
            ...DIRECT_TRIGGER,
            live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
            legacy_url: OLD_URL,
            legacy_path_route: true,
        });
        const host = fixture.nativeElement as HTMLElement;

        expect(host.textContent).toContain(
            'Live URL: https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices'
        );
        expect(host.textContent).toContain('Old URL still active');
        expect(host.textContent).toContain(OLD_URL);
        expect(host.textContent).not.toContain('Stop old URL');
    });

    it('shows no old URL line for a trigger without one', () => {
        const fixture = renderPicked({ ...DIRECT_TRIGGER, legacy_url: null, legacy_path_route: false });

        expect((fixture.nativeElement as HTMLElement).textContent).not.toContain('Old URL still active');
    });
});

describe('WebhookTriggerFieldComponent allowed senders', () => {
    const FIFTY_ADDRESSES = Array.from({ length: 50 }, (_, index) => `10.0.0.${index + 1}`);

    function listTrigger(entries: string[]): WebhookTriggerModel {
        return { ...DIRECT_TRIGGER, source_mode: 'list', allowed_source_cidrs: entries };
    }

    function host(fixture: ComponentFixture<HostComponent>): HTMLElement {
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function senderOptions(fixture: ComponentFixture<HostComponent>): HTMLButtonElement[] {
        return Array.from(host(fixture).querySelectorAll<HTMLButtonElement>('.wt-senders .segmented__option'));
    }

    function senderOptionNames(fixture: ComponentFixture<HostComponent>): string[] {
        return senderOptions(fixture).map((option) => option.textContent?.trim() ?? '');
    }

    function pickedSenderOption(fixture: ComponentFixture<HostComponent>): string {
        const picked = senderOptions(fixture).find((option) => option.getAttribute('aria-pressed') === 'true');
        return picked?.textContent?.trim() ?? '';
    }

    function pickSenderOption(fixture: ComponentFixture<HostComponent>, name: string): void {
        senderOptions(fixture)
            .find((option) => option.textContent?.trim() === name)!
            .click();
        fixture.detectChanges();
    }

    function addressInputs(fixture: ComponentFixture<HostComponent>): HTMLInputElement[] {
        return Array.from(host(fixture).querySelectorAll<HTMLInputElement>('app-string-list input'));
    }

    /** Types into a row and leaves it, as a user does. */
    function typeAddress(fixture: ComponentFixture<HostComponent>, row: number, value: string): void {
        const input = addressInputs(fixture)[row];
        input.dispatchEvent(new Event('focus'));
        input.value = value;
        input.dispatchEvent(new Event('input'));
        input.dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    function buttonByText(fixture: ComponentFixture<HostComponent>, label: string): HTMLButtonElement | undefined {
        return Array.from(host(fixture).querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => button.textContent?.trim() === label
        );
    }

    function clickButton(fixture: ComponentFixture<HostComponent>, label: string): void {
        buttonByText(fixture, label)!.click();
        fixture.detectChanges();
    }

    it('starts a new trigger at Any sender, says the secret is the only check, and shows no list', () => {
        const { fixture, field, control } = render(null);

        expect(pickedSenderOption(fixture)).toBe('Any sender');
        expect(text(fixture, '.wt-senders__hint')).toBe('The secret is the only check.');
        expect(host(fixture).querySelector('app-string-list')).toBeNull();

        field.form.controls.path.setValue('invoices-renamed');
        expect(emittedTrigger(control)).toMatchObject({ source_mode: 'any', allowed_source_cidrs: [] });
    });

    it('shows the list editor for Only these addresses and needs an entry before it is valid', () => {
        const { fixture, control } = render(DIRECT_TRIGGER);

        pickSenderOption(fixture, 'Only these addresses');

        expect(addressInputs(fixture)).toHaveLength(1);
        expect(control.valid).toBe(false);
        expect(text(fixture, '.wt-senders__error')).toBe('Add at least one address or range, or Telegram.');

        typeAddress(fixture, 0, '203.0.113.7');

        expect(control.valid).toBe(true);
        expect(text(fixture, '.wt-senders__error')).toBe('');
        expect(emittedTrigger(control)).toMatchObject({
            source_mode: 'list',
            allowed_source_cidrs: ['203.0.113.7'],
        });
    });

    it.each(['abc', '10.0.0.300', '10.0.0.0/33', '2001:db8::/129'])(
        'refuses %j with a message tied to its row',
        (entry) => {
            const { fixture, control } = render(listTrigger(['10.0.0.0/8']));

            typeAddress(fixture, 0, entry);

            const input = addressInputs(fixture)[0];
            const message = host(fixture).querySelector(`#${input.getAttribute('aria-describedby')}`);
            expect(input.getAttribute('aria-invalid')).toBe('true');
            expect(message?.textContent?.trim()).toBe('Not an IP address or CIDR range.');
            expect(control.valid).toBe(false);
        }
    );

    /** The note or error a row's input points at, null for a row without one. */
    function rowMessages(fixture: ComponentFixture<HostComponent>): (string | null)[] {
        return addressInputs(fixture).map((input) => {
            const id = input.getAttribute('aria-describedby');
            return id ? (host(fixture).querySelector(`#${id}`)?.textContent?.trim() ?? null) : null;
        });
    }

    function telegramRemoveButton(fixture: ComponentFixture<HostComponent>): HTMLButtonElement | null {
        return host(fixture).querySelector<HTMLButtonElement>('[aria-label="Remove Telegram (published ranges)"]');
    }

    it.each([
        ['the same address', '10.0.0.1', '10.0.0.1'],
        ['an address and its full-length prefix', '10.0.0.1', '10.0.0.1/32'],
    ])('notes %s listed twice on the later row only, stays valid and sends both', (_case, first, second) => {
        const { fixture, control } = render(listTrigger([]));

        typeAddress(fixture, 0, first);
        clickButton(fixture, '+ Add address');
        typeAddress(fixture, 1, second);

        expect(rowMessages(fixture)).toEqual([null, 'Already listed above.']);
        expect(addressInputs(fixture)[1].getAttribute('aria-invalid')).toBeNull();
        expect(control.valid).toBe(true);
        expect(emittedTrigger(control).allowed_source_cidrs).toEqual([first, second]);
    });

    it('notes the Telegram row when a typed preset:telegram is listed above it, and sends both', () => {
        const { fixture, control } = render(listTrigger(['10.0.0.0/8']));

        clickButton(fixture, '+ Add Telegram');
        typeAddress(fixture, 0, 'preset:telegram');

        expect(rowMessages(fixture)).toEqual([null]);
        const note = host(fixture).querySelector(`#${telegramRemoveButton(fixture)!.getAttribute('aria-describedby')}`);
        expect(note?.textContent?.trim()).toBe('Already listed above.');
        expect(control.valid).toBe(true);
        expect(emittedTrigger(control).allowed_source_cidrs).toEqual(['preset:telegram', 'preset:telegram']);
    });

    it('shows no note on the Telegram row while no typed entry repeats it', () => {
        const { fixture } = render(listTrigger(['10.0.0.0/8', 'preset:telegram']));

        expect(telegramRemoveButton(fixture)!.getAttribute('aria-describedby')).toBeNull();
        expect(text(fixture, '.wt-senders__preset-note')).toBe('');
    });

    it('moves the focus to the Telegram remove button once added, and back to Add Telegram once removed', async () => {
        const { fixture } = render(listTrigger(['10.0.0.0/8']));

        clickButton(fixture, '+ Add Telegram');
        await fixture.whenStable();
        expect(document.activeElement).toBe(telegramRemoveButton(fixture));

        telegramRemoveButton(fixture)!.click();
        fixture.detectChanges();
        await fixture.whenStable();
        expect(document.activeElement).toBe(buttonByText(fixture, '+ Add Telegram'));
    });

    it('puts the focus on the last address once Telegram is removed from a full list, as no add button is enabled', async () => {
        const { fixture } = render(listTrigger([...FIFTY_ADDRESSES, 'preset:telegram']));

        telegramRemoveButton(fixture)!.click();
        fixture.detectChanges();
        await fixture.whenStable();

        expect(buttonByText(fixture, '+ Add Telegram')?.disabled).toBe(true);
        expect(document.activeElement).toBe(addressInputs(fixture).at(-1));
    });

    it.each([
        [
            'Add Telegram',
            listTrigger(['10.0.0.0/8']),
            (fixture: ComponentFixture<HostComponent>) => [buttonByText(fixture, '+ Add Telegram')!],
        ],
        [
            'the Telegram remove button',
            listTrigger(['preset:telegram']),
            (fixture: ComponentFixture<HostComponent>) => [telegramRemoveButton(fixture)!],
        ],
        ['the address inputs', listTrigger(['10.0.0.0/8', '203.0.113.7/32']), addressInputs],
    ])('disables %s with the field', (_case, trigger, controls) => {
        const { fixture, control } = render(trigger);

        control.disable();
        fixture.detectChanges();

        expect(controls(fixture).length).toBeGreaterThan(0);
        expect(controls(fixture).every((element) => element.disabled)).toBe(true);
    });

    it.each(['0.0.0.0/0', '10.0.0.0/0', '::/0', '1.2.3.4/0.0.0.0'])(
        'refuses %j on its row as a range that covers every address',
        (entry) => {
            const { fixture, control } = render(listTrigger(['203.0.113.7/32']));

            typeAddress(fixture, 0, entry);

            expect(rowMessages(fixture)).toEqual(['Covers every address. Choose Any sender instead.']);
            expect(control.valid).toBe(false);
        }
    );

    it('takes a range that does not cover every address', () => {
        const { fixture, control } = render(listTrigger(['203.0.113.7/32']));

        typeAddress(fixture, 0, '10.0.0.0/8');

        expect(rowMessages(fixture)).toEqual([null]);
        expect(control.valid).toBe(true);
    });

    describe('when no path is required (Twilio channel dialog)', () => {
        it('stays valid and makes no trigger with an empty list and no path', () => {
            const { fixture, control } = render(null, { pathRequired: false, showAuth: false });

            pickSenderOption(fixture, 'Only these addresses');

            expect(control.valid).toBe(true);
            expect(control.value).toBeNull();
        });

        it('asks for an entry once a path is typed', () => {
            const { fixture, control } = render(null, { pathRequired: false, showAuth: false });
            pickSenderOption(fixture, 'Only these addresses');

            typePath(fixture, 'calls');
            pickOption(fixture, 'provider_type', 'Direct');

            expect(control.errors).toEqual({ allowedSendersRequired: true });
        });
    });

    it('leaves an empty row out of what is sent', () => {
        const { fixture, control } = render(listTrigger(['10.0.0.0/8']));

        clickButton(fixture, '+ Add address');
        typeAddress(fixture, 1, '   ');

        expect(control.valid).toBe(true);
        expect(emittedTrigger(control).allowed_source_cidrs).toEqual(['10.0.0.0/8']);
    });

    it('stops adding at 50 entries, Telegram included', () => {
        const { fixture, control } = render(listTrigger(FIFTY_ADDRESSES));

        expect(buttonByText(fixture, '+ Add address')?.disabled).toBe(true);
        expect(buttonByText(fixture, '+ Add Telegram')?.disabled).toBe(true);
        expect(control.valid).toBe(true);
    });

    it('counts a repeated row once: 49 addresses, a repeat of one and Telegram can be saved', () => {
        const { fixture, control } = render(listTrigger([...FIFTY_ADDRESSES.slice(0, 49), '10.0.0.1/32']));

        clickButton(fixture, '+ Add Telegram');

        expect(control.valid).toBe(true);
        expect(emittedTrigger(control).allowed_source_cidrs).toHaveLength(51);
        expect(text(fixture, '.string-list__error')).toBe('');
    });

    it.each<[string, string[]]>([
        ['51 distinct addresses', [...FIFTY_ADDRESSES, '10.0.0.1/32']],
        ['50 distinct addresses and Telegram', [...FIFTY_ADDRESSES.slice(0, 49), '10.0.0.1/32', 'preset:telegram']],
    ])('refuses %s once a repeat is changed into a new address, saying how many entries fit', (_case, entries) => {
        const { fixture, control } = render(listTrigger(entries));
        expect(control.valid).toBe(true);

        typeAddress(fixture, addressInputs(fixture).length - 1, '10.0.1.1');

        expect(control.valid).toBe(false);
        expect(text(fixture, '.string-list__error')).toBe('Up to 50 entries, Telegram included');
    });

    it.each<[string, number, boolean]>([
        ['200 rows, Telegram included', 199, true],
        ['201 rows, Telegram included', 200, false],
    ])('takes at most 200 rows in one request, repeats included: %s', (_case, addressRows, isValid) => {
        const { fixture, control } = render(
            listTrigger([...Array.from({ length: addressRows }, () => '10.0.0.1'), 'preset:telegram'])
        );

        expect(control.valid).toBe(isValid);
        expect(text(fixture, '.wt-senders__error')).toBe(
            isValid ? '' : 'Too many rows: at most 200 can be saved, repeats included.'
        );
    });

    it('lets Telegram take the 50th entry, after which no address can be added', () => {
        const { fixture, control } = render(listTrigger(FIFTY_ADDRESSES.slice(0, 49)));

        expect(buttonByText(fixture, '+ Add address')?.disabled).toBe(false);
        clickButton(fixture, '+ Add Telegram');

        expect(buttonByText(fixture, '+ Add address')?.disabled).toBe(true);
        expect(emittedTrigger(control).allowed_source_cidrs).toHaveLength(50);
        expect(control.valid).toBe(true);
    });

    it('adds Telegram once, by name, as an entry that can be removed but not typed in', () => {
        const { fixture, control } = render(listTrigger(['10.0.0.0/8']));

        clickButton(fixture, '+ Add Telegram');

        expect(text(fixture, '.wt-senders__preset-name')).toBe('Telegram (published ranges)');
        expect(addressInputs(fixture).map((input) => input.value)).toEqual(['10.0.0.0/8']);
        expect(buttonByText(fixture, '+ Add Telegram')).toBeUndefined();
        expect(emittedTrigger(control).allowed_source_cidrs).toEqual(['10.0.0.0/8', 'preset:telegram']);

        host(fixture).querySelector<HTMLButtonElement>('[aria-label="Remove Telegram (published ranges)"]')!.click();
        fixture.detectChanges();

        expect(text(fixture, '.wt-senders__preset-name')).toBe('');
        expect(buttonByText(fixture, '+ Add Telegram')).toBeDefined();
        expect(emittedTrigger(control).allowed_source_cidrs).toEqual(['10.0.0.0/8']);
    });

    it('accepts a list holding only Telegram', () => {
        const { fixture, control } = render(DIRECT_TRIGGER);

        pickSenderOption(fixture, 'Only these addresses');
        clickButton(fixture, '+ Add Telegram');

        expect(control.valid).toBe(true);
        expect(emittedTrigger(control).allowed_source_cidrs).toEqual(['preset:telegram']);
    });

    it.each<[string, WebhookTriggerModel]>([
        ['a direct trigger', DIRECT_TRIGGER],
        ['an ngrok trigger', TELEGRAM_TRIGGER],
    ])('offers only Any sender and Only these addresses for %s', (_case, trigger) => {
        const { fixture } = render(trigger);

        expect(senderOptionNames(fixture)).toEqual(['Any sender', 'Only these addresses']);
    });

    it('says under Only these addresses that other senders get 403 and the secret is still required', () => {
        const { fixture } = render(DIRECT_TRIGGER);

        pickSenderOption(fixture, 'Only these addresses');

        expect(text(fixture, '.wt-senders__hint')).toBe(
            'Requests from other addresses get 403. The secret is still required.'
        );
    });

    it.each<[string, WebhookTriggerModel, string]>([
        ['Direct to Ngrok', listTrigger(['10.0.0.0/8', 'preset:telegram']), 'Ngrok'],
        [
            'Ngrok to Direct',
            { ...TELEGRAM_TRIGGER, source_mode: 'list', allowed_source_cidrs: ['10.0.0.0/8', 'preset:telegram'] },
            'Direct',
        ],
    ])('keeps a sender list and its entries when switched from %s', (_case, trigger, provider) => {
        const { fixture, control } = render(trigger);

        pickOption(fixture, 'provider_type', provider);

        expect(pickedSenderOption(fixture)).toBe('Only these addresses');
        expect(addressInputs(fixture).map((input) => input.value)).toEqual(['10.0.0.0/8']);
        expect(text(fixture, '.wt-senders__preset-name')).toBe('Telegram (published ranges)');
        expect(emittedTrigger(control)).toMatchObject({
            source_mode: 'list',
            allowed_source_cidrs: ['10.0.0.0/8', 'preset:telegram'],
        });
    });

    describe('a stored mode the app does not write', () => {
        const UNRECOGNISED_MODE_TRIGGER = {
            ...DIRECT_TRIGGER,
            source_mode: 'unrecognised-mode',
            allowed_source_cidrs: ['10.0.0.0/8'],
        } as unknown as WebhookTriggerModel;

        it('shows it as Any sender, and saved otherwise unchanged sends no sender fields, so it is kept', () => {
            const { fixture, control } = render(UNRECOGNISED_MODE_TRIGGER);

            typePath(fixture, 'invoices-renamed');

            expect(pickedSenderOption(fixture)).toBe('Any sender');
            expect(control.valid).toBe(true);
            expect(emittedTrigger(control).path).toBe('invoices-renamed');
            expect(emittedTrigger(control)).not.toHaveProperty('source_mode');
            expect(emittedTrigger(control)).not.toHaveProperty('allowed_source_cidrs');
        });

        it('sends Any sender once the user picks it, though it was already shown', () => {
            const { fixture, control } = render(UNRECOGNISED_MODE_TRIGGER);

            pickSenderOption(fixture, 'Any sender');

            expect(emittedTrigger(control)).toMatchObject({ source_mode: 'any', allowed_source_cidrs: [] });
        });

        it('sends the list once the user picks it and adds an entry', () => {
            const { fixture, control } = render(UNRECOGNISED_MODE_TRIGGER);

            pickSenderOption(fixture, 'Only these addresses');
            typeAddress(fixture, 0, '203.0.113.7');

            expect(emittedTrigger(control)).toMatchObject({
                source_mode: 'list',
                allowed_source_cidrs: ['203.0.113.7'],
            });
        });
    });

    it('shows stored single addresses without their full-length prefix, and ranges as stored', () => {
        const { fixture } = render(listTrigger(['203.0.113.7/32', '2001:db8::1/128', '10.0.0.0/8', '2001:db8::/32']));

        expect(addressInputs(fixture).map((input) => input.value)).toEqual([
            '203.0.113.7',
            '2001:db8::1',
            '10.0.0.0/8',
            '2001:db8::/32',
        ]);
    });

    describe('read-only', () => {
        it.each<[string, WebhookTriggerModel, string]>([
            ['any', { ...DIRECT_TRIGGER, source_mode: 'any', allowed_source_cidrs: [] }, 'Any sender'],
            ['no mode', DIRECT_TRIGGER, 'Any sender'],
            [
                'list',
                listTrigger(['203.0.113.7/32', '10.0.0.0/8', 'preset:telegram']),
                '203.0.113.7 | 10.0.0.0/8 | Telegram (published ranges)',
            ],
        ])('shows %s as text, with no control to change it', (_mode, trigger, shown) => {
            const { fixture } = render(trigger, { readonly: true });

            expect(text(fixture, '.wt-senders__readonly-entry')).toBe(shown);
            expect(senderOptions(fixture)).toHaveLength(0);
            expect(host(fixture).querySelector('app-string-list')).toBeNull();
        });
    });
});

describe('WebhookTriggerFieldComponent issues panel', () => {
    it('reports an issue for path and provider_type on an untouched new form with pathRequired', () => {
        const { field } = render(null, { pathRequired: true });

        const paths = field.issues().map((issue) => issue.path);
        expect(paths).toContain('path');
        expect(paths).toContain('provider_type');
    });

    it('recomputes issues on form.events, not just valueChanges (markAllAsTouched case)', () => {
        const { field, fixture } = render(null, { pathRequired: true });
        // Prime the computed so its result is memoized.
        const before = field.issues();
        expect(before.length).toBeGreaterThan(0);

        // markAllAsTouched fires a TouchedChangeEvent on form.events, but no valueChanges.
        // The issues computed must still re-execute: that is what the `form.events` subscription buys.
        field.form.markAllAsTouched();
        fixture.detectChanges();

        // If the wiring were on valueChanges, the computed would hand back the cached array.
        // With form.events, the formTick signal increments, so a fresh array comes out.
        const after = field.issues();
        expect(after).not.toBe(before);
    });

    it('scrollToIssue focuses the Webhook Path input', () => {
        // jsdom has no scrollIntoView; the helper calls it before moving focus.
        const originalScrollIntoView = (HTMLElement.prototype as unknown as { scrollIntoView?: () => void })
            .scrollIntoView;
        (HTMLElement.prototype as unknown as { scrollIntoView: () => void }).scrollIntoView = () => {};
        try {
            const { field, fixture } = render(null, { pathRequired: true });

            field.scrollToIssue({ id: 'go', type: 'error', label: 'Path', title: 'Required', path: 'path' });
            fixture.detectChanges();

            const pathInput = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
                '[formcontrolname="path"] input'
            );
            expect(document.activeElement).toBe(pathInput);
        } finally {
            (HTMLElement.prototype as unknown as { scrollIntoView?: () => void }).scrollIntoView =
                originalScrollIntoView;
        }
    });
});
