import { HttpErrorResponse, HttpHeaders, HttpResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogData, ConfirmationDialogService } from '@shared/components';
import { Observable, of, throwError } from 'rxjs';
import { type Mock, onTestFinished } from 'vitest';

import { ToastService } from '../../../../services/notifications';
import { PluginDevelopment, PluginDevelopmentUpdate } from '../../models/plugin-development.model';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import { buildPluginDevelopment, buildPluginDevelopmentTarget } from '../../testing/plugin-fixtures';
import { PluginDevelopmentPanelComponent } from './plugin-development-panel.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const RUNTIME_FILE_NAME = 'weather-development-runtime.json';

/** What the server says of a port equal to the development API port's (serializers/development.py). */
const API_PORT_REFUSAL = 'is the development API port (PLUGINS_DEV_API_PORT); use another port';

/** A save refused with the problems listed, as the server's InvalidDevelopmentPortsError answers it. */
function refusedPorts(errors: { loc: string; message: string }[]): HttpErrorResponse {
    const summary = errors.length === 1 ? errors[0].message : `${errors.length} problems found.`;
    return new HttpErrorResponse({
        status: 400,
        error: {
            status_code: 400,
            code: 'invalid',
            message: `The development ports are invalid. ${summary}`,
            errors,
        },
    });
}

/** Replaces the browser's object URLs for one test: jsdom has none. */
function stubObjectUrls(create: (blob: Blob) => string): {
    createObjectUrl: Mock<(blob: Blob) => string>;
    revokeObjectUrl: Mock<(url: string) => void>;
} {
    const createObjectUrl = vi.fn(create);
    const revokeObjectUrl = vi.fn<(url: string) => void>();
    const originals = {
        createObjectURL: Object.getOwnPropertyDescriptor(URL, 'createObjectURL'),
        revokeObjectURL: Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL'),
    };
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: createObjectUrl });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: revokeObjectUrl });
    onTestFinished(() => {
        for (const [name, descriptor] of Object.entries(originals)) {
            if (descriptor) Object.defineProperty(URL, name, descriptor);
            else Reflect.deleteProperty(URL, name);
        }
    });
    return { createObjectUrl, revokeObjectUrl };
}

function runtimeFileResponse(body: Blob, contentDisposition: string | null): HttpResponse<Blob> {
    const headers = contentDisposition ? new HttpHeaders({ 'Content-Disposition': contentDisposition }) : undefined;
    return new HttpResponse({ body, headers, status: 200 });
}

describe('PluginDevelopmentPanelComponent', () => {
    let fixture: ComponentFixture<PluginDevelopmentPanelComponent>;
    let element: HTMLElement;
    let storage: {
        getDevelopment: Mock<(identifier: string) => Observable<PluginDevelopment>>;
        updateDevelopment: Mock<(identifier: string, update: PluginDevelopmentUpdate) => Observable<PluginDevelopment>>;
        clearDevelopment: Mock<(identifier: string) => Observable<void>>;
        downloadDevelopmentRuntimeFile: Mock<(identifier: string) => Observable<HttpResponse<Blob>>>;
    };
    let confirm: Mock<(data: ConfirmationDialogData) => Observable<boolean | 'close'>>;
    let toast: { success: Mock; error: Mock };
    let changes: number;

    async function render(development: PluginDevelopment = buildPluginDevelopment()): Promise<void> {
        storage.getDevelopment.mockReturnValue(of(development));
        fixture = TestBed.createComponent(PluginDevelopmentPanelComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', 'weather');
        fixture.componentRef.setInput('pluginName', 'Weather');
        fixture.componentInstance.changed.subscribe(() => changes++);
        await settle();
    }

    async function settle(): Promise<void> {
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    function portInput(key: string): HTMLInputElement {
        return element.querySelector<HTMLInputElement>(`[data-port="${key}"] input`)!;
    }

    function portMessage(key: string): string {
        return (
            element
                .querySelector(`[data-port="${key}"] app-input-number small`)
                ?.textContent?.replace(/\s+/g, ' ')
                .trim() ?? ''
        );
    }

    async function typePort(key: string, value: string): Promise<void> {
        const input = portInput(key);
        input.value = value;
        input.dispatchEvent(new Event('input'));
        await settle();
    }

    function button(label: string): HTMLButtonElement | undefined {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => candidate.textContent?.trim() === label
        );
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        changes = 0;
        storage = {
            getDevelopment: vi.fn(() => of(buildPluginDevelopment())),
            updateDevelopment: vi.fn(() => of(buildPluginDevelopment())),
            clearDevelopment: vi.fn(() => of(undefined)),
            downloadDevelopmentRuntimeFile: vi.fn(() =>
                of(runtimeFileResponse(new Blob(['{}']), `attachment; filename="${RUNTIME_FILE_NAME}"`))
            ),
        };
        confirm = vi.fn(() => of<boolean | 'close'>(true));
        toast = { success: vi.fn(), error: vi.fn() };
        TestBed.configureTestingModule({
            imports: [PluginDevelopmentPanelComponent],
            providers: [
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: toast },
            ],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    it('keeps a port within 1024 to 65535, then saves the ports the package can use', async () => {
        await render();
        expect(button('Save')!.disabled).toBe(true);

        await typePort('backend_port', '80');
        expect(button('Save')!.disabled).toBe(true);

        await typePort('backend_port', '65536');
        expect(button('Save')!.disabled).toBe(true);

        await typePort('backend_port', '8001');
        button('Save')!.click();
        await settle();

        expect(storage.updateDevelopment).toHaveBeenCalledWith('weather', { backend_port: 8001, spa_port: null });
        expect(changes).toBe(1);

        // A port the package cannot use is sent as null, even when one is stored.
        fixture.destroy();
        await render(
            buildPluginDevelopment({
                can_use_spa: false,
                target: buildPluginDevelopmentTarget({ backend_port: 8001, spa_port: 5173 }),
            })
        );
        await typePort('backend_port', '8002');
        button('Save')!.click();

        expect(storage.updateDevelopment).toHaveBeenLastCalledWith('weather', { backend_port: 8002, spa_port: null });
    });

    it('will not save with every port empty', async () => {
        await render(buildPluginDevelopment({ target: buildPluginDevelopmentTarget({ spa_port: null }) }));

        await typePort('backend_port', '');

        expect(button('Save')!.disabled).toBe(true);
    });

    it("shows a refused save's error on the port it names, until that port is typed in again", async () => {
        storage.updateDevelopment.mockReturnValue(
            throwError(() => refusedPorts([{ loc: 'backend_port', message: API_PORT_REFUSAL }]))
        );
        await render();

        await typePort('backend_port', '8082');
        button('Save')!.click();
        await settle();

        expect(portMessage('backend_port')).toBe(API_PORT_REFUSAL);
        expect(changes).toBe(0);

        await typePort('backend_port', '8083');

        expect(portMessage('backend_port')).toBe('');
        expect(button('Save')!.disabled).toBe(false);
    });

    it('keeps ports typed but not saved through a download and a failed stop, and starts over after a stop', async () => {
        stubObjectUrls(() => 'blob:x');
        const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
        onTestFinished(() => click.mockRestore());
        await render(buildPluginDevelopment({ target: buildPluginDevelopmentTarget() }));
        await typePort('backend_port', '9001');

        button('Download development runtime file')!.click();
        await settle();
        expect(storage.getDevelopment).toHaveBeenCalledTimes(2);
        expect(portInput('backend_port').value).toBe('9\u202f001');

        storage.clearDevelopment.mockReturnValueOnce(
            throwError(() => new HttpErrorResponse({ status: 502, statusText: 'Bad Gateway', error: '<html></html>' }))
        );
        button('Stop development')!.click();
        await settle();
        expect(storage.getDevelopment).toHaveBeenCalledTimes(3);
        expect(portInput('backend_port').value).toBe('9\u202f001');
        expect(button('Save')!.disabled).toBe(false);

        storage.getDevelopment.mockReturnValue(of(buildPluginDevelopment()));
        button('Stop development')!.click();
        await settle();
        expect(portInput('backend_port').value).toBe('');
        expect(button('Save')!.disabled).toBe(true);
    });

    it('offers Stop development while development keys are in use, even with no target', async () => {
        await render(buildPluginDevelopment({ runtime_file_issued_at: '2026-10-22T09:00:00Z' }));
        expect(button('Stop development')).toBeDefined();

        fixture.destroy();
        await render();
        expect(button('Stop development')).toBeUndefined();
    });

    it('stops development only after confirmation, then shows the state again', async () => {
        await render(buildPluginDevelopment({ target: buildPluginDevelopmentTarget() }));
        confirm.mockReturnValueOnce(of(false));

        button('Stop development')!.click();
        expect(storage.clearDevelopment).not.toHaveBeenCalled();

        button('Stop development')!.click();
        await settle();

        expect(storage.clearDevelopment).toHaveBeenCalledWith('weather');
        expect(storage.getDevelopment).toHaveBeenCalledTimes(2);
        expect(changes).toBe(1);
    });

    it('downloads the runtime file only after confirmation, under the server’s name, without reading or keeping it', async () => {
        const file = new Blob(['{"service_accounts": []}'], { type: 'application/json' });
        storage.downloadDevelopmentRuntimeFile.mockReturnValue(
            of(runtimeFileResponse(file, `attachment; filename="${RUNTIME_FILE_NAME}"`))
        );
        // Every way a page could read a Blob that this browser has.
        const readers = [
            ...(['text', 'arrayBuffer', 'stream'] as const)
                .filter((method) => typeof Blob.prototype[method] === 'function')
                .map((method) => vi.spyOn(Blob.prototype, method)),
            vi.spyOn(FileReader.prototype, 'readAsText'),
            vi.spyOn(FileReader.prototype, 'readAsArrayBuffer'),
            vi.spyOn(JSON, 'parse'),
        ];
        const loggers = (['log', 'info', 'debug', 'warn', 'error'] as const).map((method) => vi.spyOn(console, method));
        const { createObjectUrl, revokeObjectUrl } = stubObjectUrls((blob) =>
            blob === file ? 'blob:runtime-file' : 'blob:other'
        );
        const saved: { href: string; download: string }[] = [];
        const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
            this: HTMLAnchorElement
        ) {
            saved.push({ href: this.href, download: this.download });
        });
        await render(buildPluginDevelopment({ target: buildPluginDevelopmentTarget() }));

        confirm.mockReturnValueOnce(of('close'));
        button('Download development runtime file')!.click();
        expect(storage.downloadDevelopmentRuntimeFile).not.toHaveBeenCalled();

        button('Download development runtime file')!.click();
        await settle();

        expect(storage.downloadDevelopmentRuntimeFile).toHaveBeenCalledWith('weather');
        expect(createObjectUrl).toHaveBeenCalledWith(file);
        expect(saved).toEqual([{ href: 'blob:runtime-file', download: RUNTIME_FILE_NAME }]);
        expect(revokeObjectUrl).toHaveBeenCalledWith('blob:runtime-file');
        for (const reader of readers) expect(reader).not.toHaveBeenCalled();
        for (const logger of loggers) expect(logger).not.toHaveBeenCalled();
        // The issue time comes from the server again.
        expect(storage.getDevelopment).toHaveBeenCalledTimes(2);

        click.mockRestore();
        for (const spy of [...readers, ...loggers]) spy.mockRestore();
    });

    it('saves under the documented name when the server names no file', async () => {
        stubObjectUrls(() => 'blob:x');
        const names: string[] = [];
        const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
            this: HTMLAnchorElement
        ) {
            names.push(this.download);
        });
        storage.downloadDevelopmentRuntimeFile.mockReturnValue(of(runtimeFileResponse(new Blob(['{}']), null)));
        await render();

        button('Download development runtime file')!.click();
        await settle();

        expect(names).toEqual([RUNTIME_FILE_NAME]);
        click.mockRestore();
    });
});
