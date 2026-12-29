import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, GetMcpToolRequest } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { McpToolsService } from '../../services/mcp-tools/mcp-tools.service';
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

/** The tool's auth secret is one the user can't see: its id reads as null, its name comes along. */
const toolWithHiddenSecret = {
    ...existingTool,
    auth_secret_id: null,
    reference_names: { auth_secret_id: 'Vendor key' },
} as GetMcpToolRequest;

// jsdom has no ResizeObserver; the overflow directive behind <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

/** `roleCan` answers every type-level question: the role's Secrets:Use and Tools:Update among them. */
function create(selectedTool: GetMcpToolRequest | undefined, roleCan: boolean) {
    const mcpToolsService = {
        createMcpTool: vi.fn(() => of(existingTool)),
        updateMcpTool: vi.fn(() => of(existingTool)),
        getMcpTools: vi.fn(() => of([])),
    };
    TestBed.configureTestingModule({
        providers: [
            { provide: DialogRef, useValue: createFakeDialogRef() },
            { provide: DIALOG_DATA, useValue: { selectedTool } },
            { provide: McpToolsService, useValue: mcpToolsService },
            { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            {
                provide: SecretsStorageService,
                useValue: {
                    secrets: signal([]),
                    getSecrets: () => of([]),
                    selectItems: () => [{ name: 'Search key', value: 9 }],
                    isBinned: () => false,
                    maskTail: (tail: string) => tail,
                },
            },
            { provide: PermissionsService, useValue: { can: () => roleCan } },
        ],
    });
    const fixture = TestBed.createComponent(McpToolDialogComponent);
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;
    return { fixture, host, component: fixture.componentInstance, mcpToolsService };
}

function authSelect(host: HTMLElement): HTMLElement {
    return host.querySelector<HTMLElement>('app-select[formcontrolname="auth_secret_id"]')!;
}

function footerButtons(host: HTMLElement): string[] {
    return Array.from(host.querySelectorAll('.dialog-shell__footer app-button'), (button) =>
        (button.textContent ?? '').trim()
    );
}

describe('McpToolDialogComponent auth secret', () => {
    // Use is asked per secret, and only the secrets with Use are offered: the role's Secrets:Use decides nothing.
    it.each<[string, boolean]>([
        ['with', true],
        ['without', false],
    ])('sends the secret the user picked, %s Secrets:Use in the role', (_case, roleCan) => {
        const { component, mcpToolsService } = create(existingTool, roleCan);
        component.form.controls['auth_secret_id'].setValue(9);

        component.onSave();

        expect(mcpToolsService.updateMcpTool).toHaveBeenCalledWith(5, expect.objectContaining({ auth_secret_id: 9 }));
    });

    it('lets the user clear the auth secret with the "No secret" option', () => {
        const { component, mcpToolsService } = create(existingTool, false);
        component.form.controls['auth_secret_id'].setValue(null);

        component.onSave();

        expect(mcpToolsService.updateMcpTool).toHaveBeenCalledWith(
            5,
            expect.objectContaining({ auth_secret_id: null })
        );
    });

    it('shows a hidden auth secret by name, locked, and can neither replace nor clear it', () => {
        const { host } = create(toolWithHiddenSecret, true);

        expect(authSelect(host).querySelector('.selector__text')?.textContent?.trim()).toBe('Vendor key');
        expect(authSelect(host).querySelector('app-hidden-item-lock')).not.toBeNull();
        expect(authSelect(host).querySelector<HTMLButtonElement>('.selector__btn')?.disabled).toBe(true);
    });

    it('keeps a hidden auth secret on save by sending null back', () => {
        const { component, mcpToolsService } = create(toolWithHiddenSecret, true);

        component.onSave();

        expect(mcpToolsService.updateMcpTool).toHaveBeenCalledWith(
            5,
            expect.objectContaining({ auth_secret_id: null })
        );
    });
});

describe('McpToolDialogComponent Update button', () => {
    it.each<[string, ActionCode[] | undefined, boolean, boolean]>([
        ['the tool allows Edit, the role does not', [ActionCode.Read, ActionCode.Update], false, true],
        ['the tool allows only View, the role allows everything', [ActionCode.Read], true, false],
        ['the tool came without its actions: the role decides', undefined, true, true],
    ])('follows the tool when %s', (_case, entityActions, roleCan, shown) => {
        const { host } = create({ ...existingTool, entity_actions_allowed: entityActions }, roleCan);

        expect(footerButtons(host).includes('Update')).toBe(shown);
    });
});
