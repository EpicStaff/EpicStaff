import { DIALOG_DATA } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { GetToolUsage } from '../../models/tool-config.model';
import { ToolUsageDialogComponent } from './tool-usage-dialog.component';

/** jsdom has no ResizeObserver, which the overflow tooltips on the names need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

// An agent surface of an agent, or a node of a flow, the user cannot view comes as the agent's or flow's name only.
const USAGE: GetToolUsage = {
    agent_surface: [
        { id: 5, name: 'Researcher tools' },
        { id: null, name: 'Payroll bot' },
    ],
    shared_surface: [],
    inline_surface: [
        { id: 7, name: 'Billing - Fetch', node_id: 42 },
        { id: null, name: 'Salaries', node_id: null },
        { id: null, name: 'Bonuses', node_id: null },
    ],
};

function render(): HTMLElement {
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            provideFakeDialogRef(),
            { provide: DIALOG_DATA, useValue: { toolName: 'Web search', usage: USAGE } },
        ],
    });
    const fixture = TestBed.createComponent(ToolUsageDialogComponent);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

function row(host: HTMLElement, name: string): HTMLElement {
    return Array.from(host.querySelectorAll<HTMLElement>('.usage-row')).find(
        (candidate) => candidate.querySelector('.usage-name')?.textContent?.trim() === name
    )!;
}

describe('ToolUsageDialogComponent', () => {
    it('lists an agent the user cannot view by name with a lock, and offers no way to open it', () => {
        const host = render();

        const hidden = row(host, 'Payroll bot');
        expect(hidden.querySelector('[aria-label="You don\'t have access to this agent"]')).not.toBeNull();
        expect(hidden.querySelector('button')).toBeNull();
        expect(row(host, 'Researcher tools').querySelector('button')).not.toBeNull();
    });

    it('lists a flow the user cannot view by name with a lock, and offers no way to open it', () => {
        const host = render();

        const hidden = row(host, 'Salaries');
        expect(hidden.querySelector('[aria-label="You don\'t have access to this flow"]')).not.toBeNull();
        expect(hidden.querySelector('button')).toBeNull();
    });

    it('counts every entry, hidden ones included', () => {
        const host = render();

        expect(host.querySelector('.summary-section .section-count')?.textContent?.trim()).toBe('5');
        expect(host.querySelectorAll('.usage-row')).toHaveLength(5);
    });

    it('opens a visible flow at its node', () => {
        const open = vi.spyOn(window, 'open').mockReturnValue(null);
        const host = render();

        row(host, 'Billing - Fetch').querySelector<HTMLButtonElement>('button')!.click();

        expect(open).toHaveBeenCalledExactlyOnceWith('/flows/7?nodeId=42', '_blank');
    });
});
