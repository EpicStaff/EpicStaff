import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { VenvStatus } from '../../models/venv.model';
import { VenvStatusBadgeComponent } from './venv-status-badge.component';

describe('VenvStatusBadgeComponent', () => {
    let fixture: ComponentFixture<VenvStatusBadgeComponent>;

    function render(status: VenvStatus, error: string | null = null): HTMLElement {
        fixture = TestBed.createComponent(VenvStatusBadgeComponent);
        fixture.componentRef.setInput('status', status);
        fixture.componentRef.setInput('error', error);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    it.each<[VenvStatus, string, string]>([
        ['declared', 'Queued', 'neutral'],
        ['processing', 'Building', 'info'],
        ['failed', 'Failed', 'error'],
    ])('shows %s as "%s" in the %s tone', (status, label, tone) => {
        const badge = render(status).querySelector('.status-badge')!;

        expect(badge.querySelector('.status-badge__label')?.textContent?.trim()).toBe(label);
        expect(badge.classList).toContain(`status-badge--${tone}`);
    });

    it('shows no badge for a completed build', () => {
        expect(render('completed').querySelector('app-status-badge')).toBeNull();
    });

    it.each([
        ['tells why a failed build failed', 'pip: no matching distribution for numpy==0.0.1', false],
        ['has nothing to tell without an error', null, true],
    ])('%s in its tooltip', (_case, error, disabled) => {
        render('failed', error);

        const tooltip = fixture.debugElement.query(By.directive(MatTooltip)).injector.get(MatTooltip);
        expect(tooltip.disabled).toBe(disabled);
        expect(tooltip.message).toBe(error ?? '');
    });
});
