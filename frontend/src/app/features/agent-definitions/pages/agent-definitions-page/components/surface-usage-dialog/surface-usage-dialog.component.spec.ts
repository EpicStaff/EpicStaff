import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ResourceRef } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { SurfaceUsage } from '../../../../models/surface-usage.model';
import { SurfaceUsageDialogComponent } from './surface-usage-dialog.component';

describe('SurfaceUsageDialogComponent an agent or flow the user cannot view', () => {
    it.each([
        { kind: 'agent', name: 'Payroll bot' },
        { kind: 'flow', name: 'Salaries' },
    ])('lists the hidden $kind by name with a lock, and offers no way to open it', async ({ kind, name }) => {
        const usage: SurfaceUsage = {
            agents: [
                { agentId: 1, agentName: 'Researcher', placeLabel: 'Chat' },
                { agentId: null, agentName: 'Payroll bot', placeLabel: null },
            ],
            flows: [{ flowId: null, flowName: 'Salaries', nodes: [] }],
        };
        const data: { usage?: ResourceRef<SurfaceUsage | undefined> } = {};
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                { provide: DialogRef, useValue: { close: vi.fn() } },
                { provide: DIALOG_DATA, useValue: data },
            ],
        });
        data.usage = TestBed.runInInjectionContext(() => rxResource({ stream: () => of(usage) }));
        const fixture = TestBed.createComponent(SurfaceUsageDialogComponent);
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();

        const row = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.usage-row')).find(
            (candidate) => candidate.textContent?.includes(name)
        )!;
        expect(row.querySelector(`[aria-label="You don't have access to this ${kind}"]`)).not.toBeNull();
        expect(row.querySelector('button')).toBeNull();
    });
});
