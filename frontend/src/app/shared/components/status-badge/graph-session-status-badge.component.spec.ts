import { TestBed } from '@angular/core/testing';

import { GraphSessionStatus } from '../../models';
import { GraphSessionStatusBadgeComponent } from './graph-session-status-badge.component';

describe('GraphSessionStatusBadgeComponent', () => {
    // The badge collapses to its icon in a narrow header; jsdom has no ResizeObserver to watch the width with.
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.unstubAllGlobals());

    function render(status: GraphSessionStatus | null, short = false): HTMLElement {
        const fixture = TestBed.createComponent(GraphSessionStatusBadgeComponent);
        fixture.componentRef.setInput('status', status);
        fixture.componentRef.setInput('short', short);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    it.each<[string, string, string, string | null]>([
        [GraphSessionStatus.RUNNING, 'Running', 'info', '#icon-player-play'],
        [GraphSessionStatus.ERROR, 'Error', 'error', '#icon-alert-triangle'],
        [GraphSessionStatus.ENDED, 'Completed', 'accent', '#icon-check'],
        [GraphSessionStatus.WAITING_FOR_USER, 'Waiting for User', 'orange', '#icon-hourglass'],
        [GraphSessionStatus.PENDING, 'Pending', 'warning', '#icon-loader'],
        [GraphSessionStatus.EXPIRED, 'Expired', 'neutral', '#icon-expired'],
        // A stopped run draws a stop square instead of an icon.
        [GraphSessionStatus.STOP, 'Stopped', 'error', null],
        // A status from a newer backend still shows, as Unknown.
        ['archived', 'Unknown', 'neutral', '#icon-help-circle'],
    ])('shows %s as "%s" in the %s tone', (status, label, tone, iconHref) => {
        const badge = render(status as GraphSessionStatus).querySelector('.status-badge')!;

        expect(badge.querySelector('.status-badge__label')?.textContent?.trim()).toBe(label);
        expect(badge.classList).toContain(`status-badge--${tone}`);
        expect(badge.querySelector('use')?.getAttribute('href') ?? null).toBe(iconHref);
    });

    it('shows nothing before the run has a status', () => {
        expect(render(null).querySelector('app-status-badge')).toBeNull();
    });

    describe('in the sessions table (short)', () => {
        it.each<[string, string, string]>([
            [GraphSessionStatus.WAITING_FOR_USER, 'Waiting', 'orange'],
            [GraphSessionStatus.RUNNING, 'Running', 'info'],
            // A status from a newer backend still shows, as Unknown.
            ['archived', 'Unknown', 'neutral'],
        ])('shows %s as "%s" in the %s tone', (status, label, tone) => {
            const badge = render(status as GraphSessionStatus, true).querySelector('.status-badge')!;

            expect(badge.querySelector('.status-badge__label')?.textContent?.trim()).toBe(label);
            expect(badge.classList).toContain(`status-badge--${tone}`);
        });
    });

    // A table full of running rows must stay still; only the single run header pulses.
    it.each<[string, GraphSessionStatus, boolean, boolean]>([
        ['a running run in the header', GraphSessionStatus.RUNNING, false, true],
        ['a running row in the sessions table', GraphSessionStatus.RUNNING, true, false],
        ['a finished run in the header', GraphSessionStatus.ENDED, false, false],
    ])('pulses for %s: %s', (_case, status, short, pulsing) => {
        expect(render(status, short).classList.contains('is-pulsing')).toBe(pulsing);
    });
});
