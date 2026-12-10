import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Observable, of } from 'rxjs';
import type { Mock } from 'vitest';

import { ToastService } from '../../../../services/notifications';
import { PluginLimitsResponse, PluginLimitsUpdate } from '../../models/plugin-backend.model';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import { buildPluginLimits } from '../../testing/plugin-fixtures';
import { PluginLimitsFormComponent } from './plugin-limits-form.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('PluginLimitsFormComponent', () => {
    let fixture: ComponentFixture<PluginLimitsFormComponent>;
    let element: HTMLElement;
    let storage: {
        getLimits: Mock<(identifier: string) => Observable<PluginLimitsResponse>>;
        updateLimits: Mock<(identifier: string, update: PluginLimitsUpdate) => Observable<PluginLimitsResponse>>;
    };

    async function render(limits: PluginLimitsResponse = buildPluginLimits()): Promise<void> {
        storage.getLimits.mockReturnValue(of(limits));
        fixture = TestBed.createComponent(PluginLimitsFormComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', 'weather');
        await settle();
    }

    async function settle(): Promise<void> {
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    function row(key: string): HTMLTableRowElement {
        return element.querySelector<HTMLTableRowElement>(`tr[data-limit-key="${key}"]`)!;
    }

    function overrideInput(key: string): HTMLInputElement {
        return row(key).querySelector<HTMLInputElement>('app-input-number input')!;
    }

    function buttonIn(container: Element, text: string): HTMLButtonElement | undefined {
        return Array.from(container.querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => button.textContent?.trim() === text
        );
    }

    function cpuCheckbox(): HTMLInputElement {
        return row('cpu_priority').querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    }

    function saveButton(): HTMLButtonElement {
        return buttonIn(element.querySelector('.limits__footer')!, 'Save limits')!;
    }

    async function typeOverride(key: string, value: string): Promise<void> {
        const input = overrideInput(key);
        input.value = value;
        input.dispatchEvent(new Event('input'));
        await settle();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        storage = {
            getLimits: vi.fn(() => of(buildPluginLimits())),
            updateLimits: vi.fn(() => of(buildPluginLimits())),
        };
        TestBed.configureTestingModule({
            imports: [PluginLimitsFormComponent],
            providers: [
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    it('blocks an override above min(requested, platform maximum), then saves only the changed one', async () => {
        await render();
        expect(saveButton().disabled).toBe(true);

        await typeOverride('memory_mb', '300');
        expect(saveButton().disabled).toBe(true);

        await typeOverride('memory_mb', '128');
        saveButton().click();

        expect(storage.updateLimits).toHaveBeenCalledWith('weather', { overrides: { memory_mb: 128 } });
    });

    it('sends null for an override removed with Reset, and "low" for the CPU override', async () => {
        await render(
            buildPluginLimits({
                overrides: { memory_mb: 128 },
                effective: { ...buildPluginLimits().effective, memory_mb: 128 },
            })
        );

        buttonIn(row('memory_mb'), 'Reset')!.click();
        await settle();
        cpuCheckbox().click();
        await settle();
        saveButton().click();

        expect(storage.updateLimits).toHaveBeenCalledWith('weather', {
            overrides: { memory_mb: null, cpu_priority: 'low' },
        });
    });

    it('lets the database limits be lowered for a plugin with a database', async () => {
        const limits = buildPluginLimits();
        await render({
            ...limits,
            enforced: { ...limits.enforced, db_connections: true, statement_timeout_seconds: true },
            has_database: true,
        });

        expect(overrideInput('db_connections').disabled).toBe(false);
        expect(overrideInput('statement_timeout_seconds').disabled).toBe(false);
        await typeOverride('db_connections', '2');
        saveButton().click();

        expect(storage.updateLimits).toHaveBeenCalledWith('weather', { overrides: { db_connections: 2 } });
    });

    it('disables the limits the server would not apply', async () => {
        const limits = buildPluginLimits();
        await render({
            ...limits,
            enforced: { ...limits.enforced, requests_per_minute: false },
            requested: { ...limits.requested, cpu_priority: 'low' },
        });

        expect(overrideInput('db_connections').disabled).toBe(true);
        expect(overrideInput('statement_timeout_seconds').disabled).toBe(true);
        expect(overrideInput('requests_per_minute').disabled).toBe(true);
        expect(cpuCheckbox().disabled).toBe(true);
        expect(overrideInput('memory_mb').disabled).toBe(false);
    });
});
