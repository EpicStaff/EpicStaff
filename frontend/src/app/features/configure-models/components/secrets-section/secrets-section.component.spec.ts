import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode, Secret } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { SecretsSectionComponent } from './secrets-section.component';

const API_URL = 'http://api/';
const SECRETS_URL = `${API_URL}secrets/`;

function secret(id: number, name: string, { is_placeholder } = { is_placeholder: false }): Secret {
    return {
        id,
        name,
        tail: 'abcd',
        metadata: null,
        org: 1,
        created_at: '2026-10-01T10:00:00Z',
        updated_at: '2026-10-01T10:00:00Z',
        usage_count: { readable: 0, hidden: 0 },
        created_by: null,
        is_placeholder,
    };
}

const OPENAI = secret(1, 'OpenAI key');
const ANTHROPIC = secret(2, 'Anthropic key');
const SLACK = secret(3, 'Slack token');

interface ShownToast {
    type: 'success' | 'error' | 'warning' | 'info';
    message: string;
}

class ToastRecorder {
    readonly shown: ShownToast[] = [];
    success(message: string): void {
        this.shown.push({ type: 'success', message });
    }
    error(message: string): void {
        this.shown.push({ type: 'error', message });
    }
    warning(message: string): void {
        this.shown.push({ type: 'warning', message });
    }
    info(message: string): void {
        this.shown.push({ type: 'info', message });
    }
}

// jsdom has no ResizeObserver; the overflow directive behind the header's <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

function render(can: (resource: ResourceCode, action: ActionCode) => boolean = () => true): {
    fixture: ComponentFixture<SecretsSectionComponent>;
    http: HttpTestingController;
    toasts: ToastRecorder;
} {
    const toasts = new ToastRecorder();
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: API_URL } },
            { provide: PermissionsService, useValue: { can, canAny: () => true } },
            { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
            { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
            { provide: ToastService, useValue: toasts },
        ],
    });
    const fixture = TestBed.createComponent(SecretsSectionComponent);
    const http = TestBed.inject(HttpTestingController);
    return { fixture, http, toasts };
}

/** Answers the list load: the live secrets, and an unreadable recycle bin (it only names binned ones in pickers). */
function answerListLoad(http: HttpTestingController, secrets: Secret[]): void {
    http.expectOne(SECRETS_URL).flush({ results: secrets });
    http.expectOne((request) => request.url === `${SECRETS_URL}recycle-bin/`).flush(null, {
        status: 500,
        statusText: 'Server Error',
    });
}

function host(fixture: ComponentFixture<SecretsSectionComponent>): HTMLElement {
    return fixture.nativeElement as HTMLElement;
}

function selectAllRows(fixture: ComponentFixture<SecretsSectionComponent>): void {
    host(fixture)
        .querySelectorAll<HTMLElement>('.table-row')
        .forEach((row) => row.click());
    fixture.detectChanges();
}

function bulkDeleteButton(fixture: ComponentFixture<SecretsSectionComponent>): HTMLButtonElement | null {
    return host(fixture).querySelector<HTMLButtonElement>('button[aria-label^="Delete selected"]');
}

function shownNames(fixture: ComponentFixture<SecretsSectionComponent>): string[] {
    return Array.from(host(fixture).querySelectorAll('.secrets-section__name'), (name) => name.textContent!.trim());
}

describe('SecretsSectionComponent row actions by the actions on each secret', () => {
    it('offers Delete only on a secret that allows it, and disables the bulk delete while one selected secret lacks it', () => {
        const { fixture, http } = render();
        fixture.detectChanges();
        answerListLoad(http, [
            { ...OPENAI, entity_actions_allowed: [ActionCode.Read, ActionCode.Delete] },
            { ...ANTHROPIC, entity_actions_allowed: [ActionCode.Read] },
        ]);
        fixture.detectChanges();
        const rowDeletes = Array.from(host(fixture).querySelectorAll('.table-row')).map(
            (row) => row.querySelector('app-delete-button') !== null
        );

        selectAllRows(fixture);

        expect(rowDeletes).toEqual([true, false]);
        const bulkDelete = bulkDeleteButton(fixture)!;
        expect(bulkDelete.disabled).toBe(true);
        // A disabled button gets no hover, so the reason sits on its wrapper.
        const reason = fixture.debugElement
            .query((element) => element.nativeElement === bulkDelete.parentElement)
            .injector.get(MatTooltip).message;
        expect(reason).toBe("You can't delete 1 of the selected items");
    });

    it('offers Change value only on a secret that allows Update', () => {
        const { fixture, http } = render();
        fixture.detectChanges();
        answerListLoad(http, [
            { ...OPENAI, entity_actions_allowed: [ActionCode.Read, ActionCode.Update] },
            { ...ANTHROPIC, entity_actions_allowed: [ActionCode.Read] },
        ]);
        fixture.detectChanges();

        const offered = Array.from(host(fixture).querySelectorAll('.table-row')).map(
            (row) => row.querySelector('app-edit-button') !== null
        );
        expect(offered).toEqual([true, false]);
    });
});

describe('SecretsSectionComponent bulk delete', () => {
    it('deletes the rest when one secret was already deleted elsewhere, then shows the fresh list with nothing ticked', () => {
        const { fixture, http, toasts } = render();
        fixture.detectChanges();
        answerListLoad(http, [OPENAI, ANTHROPIC, SLACK]);
        fixture.detectChanges();
        selectAllRows(fixture);
        expect(bulkDeleteButton(fixture)?.getAttribute('aria-label')).toBe('Delete selected (3)');

        bulkDeleteButton(fixture)!.click();
        http.expectOne({ method: 'DELETE', url: `${SECRETS_URL}1/` }).flush(null);
        http.expectOne({ method: 'DELETE', url: `${SECRETS_URL}2/` }).flush(
            {
                type: 'client_error',
                errors: [{ code: 'not_found', detail: 'Not found.', attr: null, context: null }],
            },
            { status: 404, statusText: 'Not Found' }
        );
        http.expectOne({ method: 'DELETE', url: `${SECRETS_URL}3/` }).flush(null);

        expect(toasts.shown.map((toast) => toast.type)).toEqual(['success']);
        expect(toasts.shown[0].message).toContain('2 secrets');
        expect(toasts.shown[0].message).toContain('Anthropic key');

        fixture.detectChanges();
        answerListLoad(http, []);
        fixture.detectChanges();
        expect(shownNames(fixture)).toEqual([]);
        expect(bulkDeleteButton(fixture)).toBeNull();
        http.verify();
    });

    it('keeps a secret that failed to delete in the list, unticked, and names it in an error', () => {
        const { fixture, http, toasts } = render();
        fixture.detectChanges();
        answerListLoad(http, [OPENAI, ANTHROPIC]);
        fixture.detectChanges();
        selectAllRows(fixture);

        bulkDeleteButton(fixture)!.click();
        http.expectOne({ method: 'DELETE', url: `${SECRETS_URL}1/` }).flush(null);
        http.expectOne({ method: 'DELETE', url: `${SECRETS_URL}2/` }).flush(
            {
                type: 'server_error',
                errors: [{ code: 'unknown', detail: 'The database is unavailable.', attr: null, context: null }],
            },
            { status: 500, statusText: 'Server Error' }
        );

        expect(toasts.shown.map((toast) => toast.type)).toEqual(['success', 'error']);
        expect(toasts.shown[1].message).toContain('Anthropic key');

        fixture.detectChanges();
        answerListLoad(http, [ANTHROPIC]);
        fixture.detectChanges();
        expect(shownNames(fixture)).toEqual(['Anthropic key']);
        expect(host(fixture).querySelectorAll('.table-row.selected')).toHaveLength(0);
        expect(bulkDeleteButton(fixture)).toBeNull();
        http.verify();
    });

    it('reports no error when every selected secret was already deleted', () => {
        const { fixture, http, toasts } = render();
        fixture.detectChanges();
        answerListLoad(http, [OPENAI, ANTHROPIC]);
        fixture.detectChanges();
        selectAllRows(fixture);

        bulkDeleteButton(fixture)!.click();
        for (const id of [1, 2]) {
            http.expectOne({ method: 'DELETE', url: `${SECRETS_URL}${id}/` }).flush(null, {
                status: 404,
                statusText: 'Not Found',
            });
        }

        expect(toasts.shown.map((toast) => toast.type)).toEqual(['info']);
        answerListLoad(http, []);
        http.verify();
    });

    it('sends the deletes only once when the button is clicked again while they are in flight', () => {
        const { fixture, http } = render();
        fixture.detectChanges();
        answerListLoad(http, [OPENAI]);
        fixture.detectChanges();
        selectAllRows(fixture);

        bulkDeleteButton(fixture)!.click();
        fixture.detectChanges();
        fixture.componentInstance.onBulkDelete();

        http.expectOne({ method: 'DELETE', url: `${SECRETS_URL}1/` }).flush(null);
        answerListLoad(http, []);
        http.verify();
    });
});

/** Opens the row's Change value dialog, types `value` and saves it; the answer to the request is up to the test. */
function changeValue(fixture: ComponentFixture<SecretsSectionComponent>, name: string, value: string): void {
    const appRef = TestBed.inject(ApplicationRef);
    host(fixture).querySelector<HTMLButtonElement>(`button[aria-label="Change value of ${name}"]`)!.click();
    appRef.tick();

    const dialog = document.querySelector<HTMLElement>('app-add-secret-dialog')!;
    const valueInput = dialog.querySelector<HTMLTextAreaElement>('textarea')!;
    valueInput.value = value;
    valueInput.dispatchEvent(new Event('input'));
    appRef.tick();
    Array.from(dialog.querySelectorAll<HTMLButtonElement>('app-button button'))
        .find((button) => button.textContent!.trim() === 'Save')!
        .click();
}

describe('SecretsSectionComponent placeholder secrets', () => {
    /** The table row of a secret: the closest element around its Change value button that also shows its name. */
    function rowText(fixture: ComponentFixture<SecretsSectionComponent>, name: string): string {
        let row: Element = host(fixture).querySelector(`button[aria-label="Change value of ${name}"]`)!;
        while (!row.textContent!.includes(name)) row = row.parentElement!;
        return row.textContent!;
    }

    it('marks only the secrets that hold a placeholder value, until their value is changed', () => {
        const createdByImport = secret(4, 'Imported key', { is_placeholder: true });
        const alsoCreatedByImport = secret(5, 'Imported token', { is_placeholder: true });
        const { fixture, http } = render();
        fixture.detectChanges();
        answerListLoad(http, [OPENAI, createdByImport, alsoCreatedByImport]);
        fixture.detectChanges();

        expect(rowText(fixture, 'Imported key')).toContain('Needs value');
        expect(rowText(fixture, 'Imported token')).toContain('Needs value');
        expect(rowText(fixture, 'OpenAI key')).not.toContain('Needs value');

        changeValue(fixture, 'Imported key', 'sk-real-value');
        http.expectOne({ method: 'PUT', url: `${SECRETS_URL}4/value/` }).flush(secret(4, 'Imported key'));
        fixture.detectChanges();

        expect(rowText(fixture, 'Imported key')).not.toContain('Needs value');
        expect(rowText(fixture, 'Imported token')).toContain('Needs value');
    });
});

describe('SecretsSectionComponent row actions', () => {
    it.each([
        ['update but not delete', [ActionCode.Read, ActionCode.Update], true, false],
        ['delete but not update', [ActionCode.Read, ActionCode.Use, ActionCode.Delete], false, true],
    ])(
        'shows a user with %s on secrets only the row buttons those allow',
        (_case, granted, changeShown, deleteShown) => {
            const { fixture, http } = render(
                (resource, action) => resource === ResourceCode.Secrets && granted.includes(action)
            );
            fixture.detectChanges();
            answerListLoad(http, [OPENAI]);
            fixture.detectChanges();

            expect(host(fixture).querySelector('button[aria-label="Change value of OpenAI key"]') !== null).toBe(
                changeShown
            );
            expect(host(fixture).querySelector('button[aria-label="Delete secret"]') !== null).toBe(deleteShown);
        }
    );

    it('sends the new value to the secret whose row was clicked', () => {
        const { fixture, http } = render();
        fixture.detectChanges();
        answerListLoad(http, [OPENAI, ANTHROPIC]);
        fixture.detectChanges();

        changeValue(fixture, 'Anthropic key', 'sk-new-value');

        const request = http.expectOne({ method: 'PUT', url: `${SECRETS_URL}2/value/` });
        expect(request.request.body).toEqual({ value: 'sk-new-value' });
    });
});
