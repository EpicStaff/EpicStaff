import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import {
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { SurfaceUsage } from '../../../../models/surface-usage.model';
import { SurfaceUsageDialogComponent, SurfaceUsageDialogData } from './surface-usage-dialog.component';

/** jsdom has no ResizeObserver, which the overflow tooltip on the shell title needs. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('SurfaceUsageDialogComponent', () => {
    let dialogRef: FakeDialogRef;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function render(usage: SurfaceUsage): ComponentFixture<SurfaceUsageDialogComponent> {
        dialogRef = createFakeDialogRef();
        // The resource the opener loads the usage with, already loaded.
        const usageResource = { hasValue: () => true, value: () => usage, error: () => undefined, reload: vi.fn() };
        TestBed.configureTestingModule({
            imports: [SurfaceUsageDialogComponent],
            providers: [
                // The shell icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: { usage: usageResource } as unknown as SurfaceUsageDialogData },
            ],
        });
        const fixture = TestBed.createComponent(SurfaceUsageDialogComponent);
        fixture.detectChanges();
        return fixture;
    }

    // The opener selects the agent it is closed with.
    it('closes with the agent id when an agent is opened', () => {
        const fixture = render({
            agents: [{ agentId: 42, agentName: 'Support bot', placeLabel: 'Chat' }],
            flows: [],
        });

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('app-dialog-shell button[aria-label="Open Support bot"]')!
            .click();

        expect(dialogRef.close.mock.calls).toEqual([[42]]);
    });

    it.each([
        { kind: 'agent', name: 'Payroll bot' },
        { kind: 'flow', name: 'Salaries' },
    ])('lists a hidden $kind by name with a lock, and offers no way to open it', ({ kind, name }) => {
        const fixture = render({
            agents: [
                { agentId: 1, agentName: 'Researcher', placeLabel: 'Chat' },
                { agentId: null, agentName: 'Payroll bot', placeLabel: null },
            ],
            flows: [{ flowId: null, flowName: 'Salaries', nodes: [] }],
        });

        const row = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.usage-row')).find(
            (candidate) => candidate.textContent?.includes(name)
        )!;
        expect(row.querySelector(`[aria-label="You don't have access to this ${kind}"]`)).not.toBeNull();
        expect(row.querySelector('button')).toBeNull();
    });
});
