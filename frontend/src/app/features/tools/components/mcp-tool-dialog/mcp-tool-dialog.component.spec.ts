import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, GetMcpToolRequest, GetMeResponse, ResourceCode } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A } from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { McpToolDialogComponent } from './mcp-tool-dialog.component';

const existingTool = {
    id: 5,
    name: 'Search',
    transport: 'https://mcp.example.com/sse',
    tool_name: 'search',
    timeout: 30,
    auth_secret_id: 7,
    init_timeout: 10,
} as GetMcpToolRequest;

/** A signed-in user who set the timeouts of new MCP tools in their settings. */
function userWithMyTimeouts(): GetMeResponse {
    const user = memberOf(ORGANIZATION_A);
    return {
        ...user,
        preferences: {
            ...user.preferences,
            code: { ...user.preferences.code, mcp_timeout: 120, mcp_init_timeout: 25 },
        },
    };
}

function create(canUseSecrets: boolean, selectedTool?: GetMcpToolRequest) {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: DialogRef, useValue: { close: vi.fn(), keydownEvents: new Subject<KeyboardEvent>() } },
            { provide: DIALOG_DATA, useValue: { selectedTool } },
            { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            { provide: ProfileService, useValue: { currentUserSignal: signal(userWithMyTimeouts()) } },
            {
                provide: SecretsStorageService,
                useValue: {
                    secrets: signal([]),
                    getSecrets: () => of([]),
                    selectItems: () => [],
                    isBinned: () => false,
                    maskTail: (tail: string) => tail,
                },
            },
            {
                provide: PermissionsService,
                useValue: {
                    can: (resource: ResourceCode, action: ActionCode) =>
                        resource === ResourceCode.Secrets && action === ActionCode.Use ? canUseSecrets : true,
                },
            },
        ],
    });
    // The form controls are driven directly: the shared select/input widgets are not under test here.
    TestBed.overrideComponent(McpToolDialogComponent, { set: { template: '', imports: [] } });
    const fixture = TestBed.createComponent(McpToolDialogComponent);
    fixture.detectChanges();
    return { component: fixture.componentInstance, httpMock: TestBed.inject(HttpTestingController) };
}

describe('McpToolDialogComponent auth secret on save', () => {
    // The unique-name check waits 500 ms before querying; fake timers keep it from firing after the test.
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it.each([
        ['keeps the stored secret on update without secrets Use', false, existingTool, 9, 'PUT', 7],
        ['sends no secret on create without secrets Use', false, undefined, 9, 'POST', null],
        ['sends the picked secret with secrets Use', true, existingTool, 9, 'PUT', 9],
        ['clears the secret with "No secret" when the user has secrets Use', true, existingTool, null, 'PUT', null],
    ])('%s', (_name, canUseSecrets, selectedTool, pickedSecretId, method, expectedSecretId) => {
        const { component, httpMock } = create(canUseSecrets, selectedTool);
        component.form.patchValue({
            name: 'Search',
            transport: 'https://mcp.example.com/sse',
            tool_name: 'search',
            auth_secret_id: pickedSecretId,
        });

        component.onSave();

        const request = httpMock.expectOne((req) => req.url.startsWith('/api/mcp-tools/') && req.method === method);
        expect(request.request.body.auth_secret_id).toBe(expectedSecretId);
    });
});

describe('McpToolDialogComponent timeouts on save', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it.each([
        ['a new tool sends the timeouts from my settings', undefined, 'POST', { timeout: 120, init_timeout: 25 }],
        [
            'an existing tool keeps its own timeouts',
            { ...existingTool, timeout: 45, init_timeout: 5 },
            'PUT',
            { timeout: 45, init_timeout: 5 },
        ],
    ])('%s', (_name, selectedTool, method, expectedTimeouts) => {
        const { component, httpMock } = create(true, selectedTool);
        component.form.patchValue({ name: 'Search', transport: 'https://mcp.example.com/sse', tool_name: 'search' });

        component.onSave();

        const request = httpMock.expectOne((req) => req.url.startsWith('/api/mcp-tools/') && req.method === method);
        expect(request.request.body).toEqual(expect.objectContaining(expectedTimeouts));
    });
});
