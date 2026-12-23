import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, GetMcpToolRequest, ResourceCode } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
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

function create(canUseSecrets: boolean, selectedTool?: GetMcpToolRequest) {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: DialogRef, useValue: createFakeDialogRef() },
            { provide: DIALOG_DATA, useValue: { selectedTool } },
            { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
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
