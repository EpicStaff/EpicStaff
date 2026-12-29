import { OverlayContainer } from '@angular/cdk/overlay';
import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { Secret, WebhookTriggerModel, WebhookTriggerWrite } from '@shared/models';
import { SecretsStorageService, WebhookTriggerService } from '@shared/services';
import { of, Subject } from 'rxjs';

import { WebhookTriggerFieldComponent } from './webhook-trigger-field.component';

const BOT_SECRET = { id: 7, name: 'Bot secret', tail: 'eqwe' } as Secret;
const OTHER_SECRET = { id: 8, name: 'Other secret', tail: 'zzzz' } as Secret;

const TELEGRAM_TRIGGER: WebhookTriggerModel = {
    id: 3,
    path: 'telegram-bot',
    auth: { kind: 'telegram', secret_tail: 'eqwe', secret_id: BOT_SECRET.id },
    is_enabled: true,
};

const INVOICES_TRIGGER: WebhookTriggerModel = {
    id: 4,
    path: 'invoices',
    live_url: 'https://epicstaff.example.com/webhooks/invoices',
    auth: { kind: 'webhook', secret_tail: 'zzzz', secret_id: OTHER_SECRET.id },
    is_enabled: true,
};

@Component({
    template: `<app-webhook-trigger-field
        [formControl]="control"
        [allowPickExisting]="false"
        [readonly]="readonly"
    />`,
    imports: [ReactiveFormsModule, WebhookTriggerFieldComponent],
})
class HostComponent {
    readonly control = new FormControl<WebhookTriggerWrite | null>(null);
    readonly = false;
}

function render(trigger: WebhookTriggerModel | null, options: { readonly?: boolean } = {}) {
    const secrets = [BOT_SECRET, OTHER_SECRET];
    TestBed.configureTestingModule({
        providers: [
            { provide: WebhookTriggerService, useValue: { list: () => of([]), changed$: new Subject<void>() } },
            {
                provide: SecretsStorageService,
                useValue: {
                    getSecrets: () => of(secrets),
                    maskTail: (tail: string) => `••••${tail}`,
                    selectItems: () =>
                        secrets.map((secret) => ({ name: secret.name, value: secret.id, tip: `••••${secret.tail}` })),
                    isBinned: () => false,
                },
            },
        ],
    });
    const fixture = TestBed.createComponent(HostComponent);
    fixture.componentInstance.readonly = options.readonly ?? false;
    fixture.componentInstance.control.setValue(trigger);
    fixture.detectChanges();
    const field = fixture.debugElement.query(By.directive(WebhookTriggerFieldComponent))
        .componentInstance as WebhookTriggerFieldComponent;
    return { fixture, field, control: fixture.componentInstance.control };
}

function host(fixture: ComponentFixture<HostComponent>): HTMLElement {
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

/** Picks an option of a select the way a user does: open it, click the option. */
function pickOption(fixture: ComponentFixture<HostComponent>, controlName: string, name: string): void {
    host(fixture)
        .querySelector<HTMLButtonElement>(`app-select[formcontrolname="${controlName}"] .selector__btn`)!
        .click();
    fixture.detectChanges();
    const options = TestBed.inject(OverlayContainer)
        .getContainerElement()
        .querySelectorAll<HTMLButtonElement>('.selector__option');
    Array.from(options)
        .find((option) => option.querySelector('.selector__text')?.textContent?.trim() === name)!
        .click();
    fixture.detectChanges();
}

function typeInto(fixture: ComponentFixture<HostComponent>, input: HTMLInputElement, value: string): void {
    input.dispatchEvent(new Event('focus'));
    input.value = value;
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    fixture.detectChanges();
}

function typePath(fixture: ComponentFixture<HostComponent>, path: string): void {
    typeInto(fixture, host(fixture).querySelector<HTMLInputElement>('[formcontrolname="path"] input')!, path);
}

function buttonByText(fixture: ComponentFixture<HostComponent>, label: string): HTMLButtonElement | undefined {
    return Array.from(host(fixture).querySelectorAll<HTMLButtonElement>('button')).find(
        (button) => button.textContent?.trim() === label
    );
}

function addressInputs(fixture: ComponentFixture<HostComponent>): HTMLInputElement[] {
    return Array.from(host(fixture).querySelectorAll<HTMLInputElement>('app-string-list input'));
}

function clickButton(fixture: ComponentFixture<HostComponent>, label: string): void {
    Array.from(host(fixture).querySelectorAll<HTMLButtonElement>('button, .segmented__option'))
        .find((button) => button.textContent?.trim() === label)!
        .click();
    fixture.detectChanges();
}

function emitted(control: FormControl<WebhookTriggerWrite | null>): Record<string, unknown> {
    return control.value as unknown as Record<string, unknown>;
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
    it('sends a new trigger with its path, auth kind and secret, dropping the secret when the kind changes', () => {
        const { fixture, control } = render(null);

        typePath(fixture, 'orders');
        pickOption(fixture, 'auth_kind', 'Webhook Node');
        pickOption(fixture, 'auth_secret_id', 'Bot secret');

        expect(control.valid).toBe(true);
        expect(emitted(control)).toMatchObject({ path: 'orders', auth_kind: 'webhook', auth_secret_id: 7 });

        pickOption(fixture, 'auth_kind', 'Telegram Node');

        expect(emitted(control)['auth_kind']).toBe('telegram');
        expect('auth_secret_id' in emitted(control)).toBe(false);
    });

    it('sends auth_secret_id for an existing trigger only when a different secret is picked, never auth_kind', () => {
        const { fixture, control } = render(TELEGRAM_TRIGGER);

        typePath(fixture, 'telegram-bot-renamed');

        expect(emitted(control)['path']).toBe('telegram-bot-renamed');
        expect('auth_kind' in emitted(control)).toBe(false);
        expect('auth_secret_id' in emitted(control)).toBe(false);

        pickOption(fixture, 'auth_secret_id', 'Other secret');

        expect(emitted(control)['auth_secret_id']).toBe(8);
        expect('auth_kind' in emitted(control)).toBe(false);

        pickOption(fixture, 'auth_secret_id', 'Bot secret');

        expect('auth_secret_id' in emitted(control)).toBe(false);
    });

    it('blocks a sender list until its entries are valid, and sends them with Telegram, empty rows left out', () => {
        const { fixture, control } = render(INVOICES_TRIGGER);

        clickButton(fixture, 'Only these addresses');
        expect(control.valid).toBe(false);

        const firstRow = () => host(fixture).querySelector<HTMLInputElement>('app-string-list input')!;
        typeInto(fixture, firstRow(), '0.0.0.0/0');
        expect(control.valid).toBe(false);

        typeInto(fixture, firstRow(), '203.0.113.7');
        clickButton(fixture, '+ Add address');
        typeInto(fixture, host(fixture).querySelectorAll<HTMLInputElement>('app-string-list input')[1], '   ');
        clickButton(fixture, '+ Add Telegram');

        expect(control.valid).toBe(true);
        expect(emitted(control)).toMatchObject({
            source_mode: 'list',
            allowed_source_cidrs: ['203.0.113.7', 'preset:telegram'],
        });
    });

    it('keeps a stored sender mode the app does not write: an unrelated edit sends no sender fields', () => {
        const { fixture, control } = render({
            ...INVOICES_TRIGGER,
            source_mode: 'unrecognised-mode',
            allowed_source_cidrs: ['10.0.0.0/8'],
        } as unknown as WebhookTriggerModel);

        typePath(fixture, 'invoices-renamed');

        expect(control.valid).toBe(true);
        expect(emitted(control)['path']).toBe('invoices-renamed');
        expect(emitted(control)).not.toHaveProperty('source_mode');
        expect(emitted(control)).not.toHaveProperty('allowed_source_cidrs');
    });

    it.each<[string, number | null]>([
        ['missing from the secrets list', 99],
        ['not known (null)', null],
    ])('keeps a current secret %s: an edit sends neither auth_kind nor auth_secret_id', (_case, secretId) => {
        const { fixture, control } = render({
            ...TELEGRAM_TRIGGER,
            auth: { kind: 'telegram', secret_tail: 'eqwe', secret_id: secretId },
        });

        typePath(fixture, 'telegram-bot-renamed');

        expect(emitted(control)['path']).toBe('telegram-bot-renamed');
        expect('auth_kind' in emitted(control)).toBe(false);
        expect('auth_secret_id' in emitted(control)).toBe(false);
    });

    it('requires an auth strategy for a stored trigger that has none', () => {
        const { control } = render({ ...TELEGRAM_TRIGGER, auth: null });

        expect(control.errors).toEqual({ authKindRequired: true });
    });

    it('leaves no input to type into when read-only, only the help buttons that explain the fields', () => {
        const { fixture } = render(TELEGRAM_TRIGGER, { readonly: true });

        const controls = Array.from(host(fixture).querySelectorAll('input, button')).filter(
            (control) => !control.closest('app-help-tooltip')
        );
        expect(controls).toHaveLength(0);
    });

    it('sends Any sender for a new trigger', () => {
        const { fixture, control } = render(null);

        typePath(fixture, 'orders');

        expect(emitted(control)).toMatchObject({ source_mode: 'any', allowed_source_cidrs: [] });
    });

    it('sends Any sender for a stored mode the app does not write once the user picks it', () => {
        const { fixture, control } = render({
            ...INVOICES_TRIGGER,
            source_mode: 'unrecognised-mode',
            allowed_source_cidrs: ['10.0.0.0/8'],
        } as unknown as WebhookTriggerModel);

        clickButton(fixture, 'Any sender');

        expect(emitted(control)).toMatchObject({ source_mode: 'any', allowed_source_cidrs: [] });
    });

    it.each<[string, WebhookTriggerModel | null, string | null, string]>([
        ['an empty path', null, null, 'path'],
        ['a path with a space', null, 'my hook', 'path'],
        [
            'an empty sender list',
            { ...INVOICES_TRIGGER, source_mode: 'list', allowed_source_cidrs: [] },
            null,
            'allowed_source_addresses',
        ],
    ])('blocks %s and reports it against its control', (_case, trigger, path, controlPath) => {
        const { fixture, field, control } = render(trigger);
        if (path !== null) typePath(fixture, path);

        expect(control.valid).toBe(false);
        expect(field.issues().filter((issue) => issue.path === controlPath)).toHaveLength(1);
    });

    describe('going to an issue', () => {
        // jsdom has no scrollIntoView, which going to an issue calls on its control.
        beforeEach(() => (Element.prototype.scrollIntoView = vi.fn()));
        afterEach(() => delete (Element.prototype as Partial<Element>).scrollIntoView);

        it('puts the focus in the sender list for an empty sender list', () => {
            const { fixture, field } = render({ ...INVOICES_TRIGGER, source_mode: 'list', allowed_source_cidrs: [] });
            const issue = field.issues().find(({ path }) => path === 'allowed_source_addresses')!;

            field.scrollToIssue(issue);

            expect(document.activeElement).toBe(addressInputs(fixture)[0]);
        });
    });
});

describe('WebhookTriggerFieldComponent allowed sender limits', () => {
    const FIFTY_ADDRESSES = Array.from({ length: 50 }, (_, index) => `10.0.0.${index + 1}`);

    function listTrigger(entries: string[]): WebhookTriggerModel {
        return { ...INVOICES_TRIGGER, source_mode: 'list', allowed_source_cidrs: entries };
    }

    function removeTelegram(fixture: ComponentFixture<HostComponent>): void {
        host(fixture).querySelector<HTMLButtonElement>('[aria-label="Remove Telegram (published ranges)"]')!.click();
        fixture.detectChanges();
    }

    it.each([
        ['the same address', '10.0.0.1', '10.0.0.1'],
        ['an address and its full-length prefix', '10.0.0.1', '10.0.0.1/32'],
    ])('lets %s listed twice be saved, sending both', (_case, first, second) => {
        const { fixture, control } = render(listTrigger([]));

        typeInto(fixture, addressInputs(fixture)[0], first);
        clickButton(fixture, '+ Add address');
        typeInto(fixture, addressInputs(fixture)[1], second);

        expect(control.valid).toBe(true);
        expect(emitted(control)['allowed_source_cidrs']).toEqual([first, second]);
    });

    it('lets a typed preset:telegram and the Telegram row be saved together, sending both', () => {
        const { fixture, control } = render(listTrigger(['10.0.0.0/8']));

        clickButton(fixture, '+ Add Telegram');
        typeInto(fixture, addressInputs(fixture)[0], 'preset:telegram');

        expect(control.valid).toBe(true);
        expect(emitted(control)['allowed_source_cidrs']).toEqual(['preset:telegram', 'preset:telegram']);
    });

    it('adds Telegram as one entry and drops it from what is sent once removed', () => {
        const { fixture, control } = render(listTrigger(['10.0.0.0/8']));

        clickButton(fixture, '+ Add Telegram');
        expect(emitted(control)['allowed_source_cidrs']).toEqual(['10.0.0.0/8', 'preset:telegram']);

        removeTelegram(fixture);
        expect(emitted(control)['allowed_source_cidrs']).toEqual(['10.0.0.0/8']);
    });

    it('accepts a list holding only Telegram', () => {
        const { fixture, control } = render(INVOICES_TRIGGER);

        clickButton(fixture, 'Only these addresses');
        clickButton(fixture, '+ Add Telegram');

        expect(control.valid).toBe(true);
        expect(emitted(control)['allowed_source_cidrs']).toEqual(['preset:telegram']);
    });

    it('stops adding at 50 entries, Telegram included', () => {
        const { fixture, control } = render(listTrigger(FIFTY_ADDRESSES));

        expect(buttonByText(fixture, '+ Add address')?.disabled).toBe(true);
        expect(buttonByText(fixture, '+ Add Telegram')?.disabled).toBe(true);
        expect(control.valid).toBe(true);
    });

    it('lets Telegram take the 50th entry, after which no address can be added', () => {
        const { fixture, control } = render(listTrigger(FIFTY_ADDRESSES.slice(0, 49)));

        expect(buttonByText(fixture, '+ Add address')?.disabled).toBe(false);
        clickButton(fixture, '+ Add Telegram');

        expect(buttonByText(fixture, '+ Add address')?.disabled).toBe(true);
        expect(emitted(control)['allowed_source_cidrs']).toHaveLength(50);
        expect(control.valid).toBe(true);
    });

    it('counts a repeated row once: 49 addresses, a repeat of one and Telegram can be saved', () => {
        const { fixture, control } = render(listTrigger([...FIFTY_ADDRESSES.slice(0, 49), '10.0.0.1/32']));

        clickButton(fixture, '+ Add Telegram');

        expect(control.valid).toBe(true);
        expect(emitted(control)['allowed_source_cidrs']).toHaveLength(51);
    });

    it.each<[string, string[]]>([
        ['51 distinct addresses', [...FIFTY_ADDRESSES, '10.0.0.1/32']],
        ['50 distinct addresses and Telegram', [...FIFTY_ADDRESSES.slice(0, 49), '10.0.0.1/32', 'preset:telegram']],
    ])('blocks %s once a repeat is changed into a new address', (_case, entries) => {
        const { fixture, control } = render(listTrigger(entries));
        expect(control.valid).toBe(true);

        typeInto(fixture, addressInputs(fixture).at(-1)!, '10.0.1.1');

        expect(control.valid).toBe(false);
    });

    it.each<[string, number, boolean]>([
        ['200 rows, Telegram included', 199, true],
        ['201 rows, Telegram included', 200, false],
    ])('takes at most 200 rows in one request, repeats included: %s', (_case, addressRows, isValid) => {
        const { control } = render(
            listTrigger([...Array.from({ length: addressRows }, () => '10.0.0.1'), 'preset:telegram'])
        );

        expect(control.valid).toBe(isValid);
    });
});

describe('WebhookTriggerFieldComponent with an existing trigger picked', () => {
    @Component({
        template: `<app-webhook-trigger-field [formControl]="control" />`,
        imports: [ReactiveFormsModule, WebhookTriggerFieldComponent],
    })
    class ExistingTriggerHostComponent {
        readonly control = new FormControl<number | null>(null);
    }

    function renderPicked(trigger: WebhookTriggerModel): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: WebhookTriggerService,
                    useValue: { list: () => of([trigger]), changed$: new Subject<void>() },
                },
                {
                    provide: SecretsStorageService,
                    useValue: { getSecrets: () => of([]), selectItems: () => [], isBinned: () => false },
                },
            ],
        });
        const fixture = TestBed.createComponent(ExistingTriggerHostComponent);
        fixture.componentInstance.control.setValue(trigger.id!);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    it.each([
        ['marks a switched-off trigger Offline, as an error', false, ['Offline']],
        ['marks a trigger that is on with nothing', true, []],
    ])('%s', (_case, isEnabled, shown) => {
        const element = renderPicked({ ...INVOICES_TRIGGER, is_enabled: isEnabled });

        const badges = Array.from(element.querySelectorAll('.wt-hint .status-badge'));
        expect(badges.map((badge) => badge.querySelector('.status-badge__label')?.textContent?.trim())).toEqual(shown);
        badges.forEach((badge) => expect(badge.classList).toContain('status-badge--error'));
    });
});
