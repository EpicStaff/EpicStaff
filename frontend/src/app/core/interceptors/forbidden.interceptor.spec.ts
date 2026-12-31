import { HttpClient, HttpContext, HttpErrorResponse, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { extractErrorCode } from '@shared/utils';
import { firstValueFrom } from 'rxjs';
import type { Mock } from 'vitest';

import { ActiveOrgService } from '../../services/auth/active-org.service';
import { PermissionsService } from '../../services/auth/permissions.service';
import { ProfileService } from '../../services/auth/profile.service';
import {
    answerUserLoad,
    API_URL,
    memberOf,
    ORGANIZATION_A,
    ORGANIZATION_B,
    PROFILE_URL,
} from '../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../services/config';
import { ToastMessage, ToastService } from '../../services/notifications';
import { entityRefusalEnvelope } from '../../shared/testing/error-envelope.testing';
import { activeOrgInterceptor } from './active-org.interceptor';
import { forbiddenInterceptor } from './forbidden.interceptor';
import { wasHandledByForbiddenInterceptor } from './forbidden-interceptor-handled.util';
import { INLINE_FORBIDDEN_CODES } from './inline-forbidden-codes.context';
import { SKIP_FORBIDDEN_RELOAD } from './skip-forbidden-reload.context';

const CURRENT_PAGE = '/agents';

/** A 403 as the backend sends it: the error envelope. */
function forbidden(code: string, message: string): object {
    return { type: 'client_error', errors: [{ code, detail: message, attr: null, context: null }] };
}

describe('forbiddenInterceptor', () => {
    let http: HttpTestingController;
    let navigateByUrl: Mock<(url: string) => Promise<boolean>>;

    beforeEach(() => {
        navigateByUrl = vi.fn(() => Promise.resolve(true));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(withInterceptors([activeOrgInterceptor, forbiddenInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                { provide: Router, useValue: { url: CURRENT_PAGE, navigateByUrl } as unknown as Router },
            ],
        });
        http = TestBed.inject(HttpTestingController);

        // Signed in to Organization A, as the app's bootstrap leaves the session.
        TestBed.inject(ProfileService).bootstrapUser().subscribe();
        answerUserLoad(http, memberOf(ORGANIZATION_A, ORGANIZATION_B));
    });

    afterEach(() => {
        localStorage.clear();
        try {
            http.verify();
        } finally {
            // A request left open fails only its own test, not every test after it.
            TestBed.resetTestingModule();
        }
    });

    /** Sends a request whose errors land in the returned list. */
    function send(url: string, context = new HttpContext()): HttpErrorResponse[] {
        const errors: HttpErrorResponse[] = [];
        TestBed.inject(HttpClient)
            .get(url, { context })
            .subscribe({ error: (error: HttpErrorResponse) => errors.push(error) });
        return errors;
    }

    function refuse(url: string, body: object | null): void {
        http.expectOne(url).flush(body, { status: 403, statusText: 'Forbidden' });
    }

    async function shownToasts(): Promise<Pick<ToastMessage, 'type' | 'message'>[]> {
        const toasts = await firstValueFrom(TestBed.inject(ToastService).toasts$);
        return toasts.map(({ type, message }) => ({ type, message }));
    }

    /** The addresses the router was sent to, after the navigations a re-entry chains have run. */
    async function navigations(): Promise<string[]> {
        await Promise.resolve();
        return navigateByUrl.mock.calls.map(([url]) => url);
    }

    it.each([
        'built_in_model_immutable',
        'in_use_restricted',
        'key_value_mode_denied',
        'flow_with_trigger_nodes_requires_use_permission',
        'code_with_secrets_requires_secrets_use_permission',
        'agent_with_owned_surfaces_requires_surfaces_create_permission',
        'built_in_tool_copy_requires_venv_create_permission',
        // A flow save that changes Human approval node approvers without Flows:Use; the save shows the message.
        'approvers_need_run_permission',
    ])('passes a %s 403 to the caller with no toast, reload or navigation', async (code) => {
        const errors = send('/api/flows/1/');

        refuse('/api/flows/1/', forbidden(code, 'Refused by a rule on this row.'));

        expect(errors.map((error) => extractErrorCode(error))).toEqual([code]);
        http.expectNone(PROFILE_URL);
        expect(await shownToasts()).toEqual([]);
        expect(await navigations()).toEqual([]);
    });

    it.each([
        {
            code: 'entity_permission_denied',
            body: entityRefusalEnvelope(`You can't edit the flow "Billing": your role does not have Edit on it.`, {
                denied_entities: [{ entity_type: 'flow', id: 4, name: 'Billing', action: 'update' }],
            }),
            toast: `You can't edit the flow "Billing": your role does not have Edit on it.`,
        },
        {
            code: 'trigger_nodes_require_use_permission',
            body: entityRefusalEnvelope(
                'Creating trigger nodes requires Run on their flows.',
                {
                    denied_entities: [
                        { entity_type: 'flow', id: 4, name: 'Billing', action: 'use' },
                        { entity_type: 'flow', id: null, name: 'Payroll', action: 'use' },
                    ],
                    has_hidden_denied_entities: true,
                },
                'trigger_nodes_require_use_permission'
            ),
            toast: `Creating trigger nodes requires Run on their flows. Not allowed: Flow "Billing", Flow "Payroll" … and some you don't have access to.`,
        },
    ])(
        'shows a $code 403 with the refused items, keeps the session and fails the caller',
        async ({ code, body, toast }) => {
            const errors = send('/api/flows/1/');

            refuse('/api/flows/1/', body);

            expect(errors.map((error) => extractErrorCode(error))).toEqual([code]);
            expect(await shownToasts()).toEqual([{ type: 'error', message: toast }]);
            http.expectNone(PROFILE_URL);
            expect(await navigations()).toEqual([]);
        }
    );

    it('leaves an entity_permission_denied 403 to a caller that shows it inline', async () => {
        const errors: HttpErrorResponse[] = [];
        TestBed.inject(HttpClient)
            .get('/api/flows/1/', { context: new HttpContext().set(SKIP_FORBIDDEN_RELOAD, true) })
            .subscribe({ error: (error: HttpErrorResponse) => errors.push(error) });

        refuse('/api/flows/1/', forbidden('entity_permission_denied', `You can't edit the flow "Billing".`));

        expect(errors.map((error) => extractErrorCode(error))).toEqual(['entity_permission_denied']);
        expect(await shownToasts()).toEqual([]);
        http.expectNone(PROFILE_URL);
    });

    describe('a caller that shows some 403 codes inline', () => {
        const INLINE = new HttpContext().set(INLINE_FORBIDDEN_CODES, new Set(['entity_permission_denied']));

        function sendShowingInline(url: string): HttpErrorResponse[] {
            const errors: HttpErrorResponse[] = [];
            TestBed.inject(HttpClient)
                .post(url, {}, { context: INLINE })
                .subscribe({ error: (error: HttpErrorResponse) => errors.push(error) });
            return errors;
        }

        it('gets a listed code with no toast and no reload, and stays the one to tell about it', async () => {
            const errors = sendShowingInline('/api/graphs/1/save/');

            refuse('/api/graphs/1/save/', forbidden('entity_permission_denied', `You can't give a machine Edit.`));

            expect(errors.map((error) => extractErrorCode(error))).toEqual(['entity_permission_denied']);
            expect(wasHandledByForbiddenInterceptor(errors[0], INLINE)).toBe(false);
            expect(await shownToasts()).toEqual([]);
            http.expectNone(PROFILE_URL);
        });

        it('still reloads the user for any other 403, which may mean the role changed', async () => {
            const errors = sendShowingInline('/api/graphs/1/save/');

            refuse('/api/graphs/1/save/', forbidden('permission_denied', 'You do not have access to this resource.'));
            answerUserLoad(http, memberOf(ORGANIZATION_A, ORGANIZATION_B));

            expect(errors.map((error) => error.status)).toEqual([403]);
            expect(wasHandledByForbiddenInterceptor(errors[0], INLINE)).toBe(true);
            expect(await shownToasts()).toEqual([
                { type: 'error', message: 'You do not have access to this resource.' },
            ]);
            expect(await navigations()).toEqual(['/profile', CURRENT_PAGE]);
        });
    });

    // A request a role is never allowed to make must not reload the page, or the page re-sends it and loops.
    it('passes a 403 on a request marked SKIP_FORBIDDEN_RELOAD to the caller untouched', async () => {
        const errors = send('/api/secrets/', new HttpContext().set(SKIP_FORBIDDEN_RELOAD, true));

        refuse('/api/secrets/', forbidden('permission_denied', 'You do not have access to this resource.'));

        expect(errors.map((error) => error.status)).toEqual([403]);
        http.expectNone(PROFILE_URL);
        expect(await shownToasts()).toEqual([]);
        expect(await navigations()).toEqual([]);
    });

    it.each([['a stale-permissions', 'permission_denied', 'You do not have access to this resource.']])(
        'shows %s 403 once, reloads the user, re-enters the page, then fails the caller',
        async (_case, code, message) => {
            const errors = send('/api/flows/1/');

            refuse('/api/flows/1/', forbidden(code, message));

            expect(await shownToasts()).toEqual([{ type: 'error', message }]);
            expect(errors).toEqual([]);

            answerUserLoad(http, memberOf(ORGANIZATION_A, ORGANIZATION_B));

            expect(errors.map((error) => error.status)).toEqual([403]);
            expect(TestBed.inject(ActiveOrgService).activeOrgId()).toBe(ORGANIZATION_A.id);
            expect(await navigations()).toEqual(['/profile', CURRENT_PAGE]);
            expect(await shownToasts()).toHaveLength(1);
        }
    );

    it('reloads once for three requests refused because the active organization was deactivated, and switches to the remaining org', async () => {
        const errorLists = [send('/api/flows/'), send('/api/agents/'), send('/api/tools/')];

        for (const url of ['/api/flows/', '/api/agents/', '/api/tools/']) {
            refuse(url, forbidden('organization_deactivated', 'This organization has been deactivated.'));
        }
        // One reload for all three: a second profile request here would fail `expectOne`.
        answerUserLoad(http, memberOf(ORGANIZATION_B));

        expect((await shownToasts()).map((toast) => toast.type)).toEqual(['warning']);
        expect(errorLists.map((list) => list.map((error) => error.status))).toEqual([[403], [403], [403]]);
        expect(TestBed.inject(ActiveOrgService).activeOrgId()).toBe(ORGANIZATION_B.id);
        expect(TestBed.inject(PermissionsService).active()?.org_id).toBe(ORGANIZATION_B.id);
        expect(await navigations()).toEqual(['/profile', CURRENT_PAGE]);
    });
});
