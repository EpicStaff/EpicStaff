import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { StatusBadgeComponent } from './status-badge.component';

type ProjectedMark = 'none' | 'status-mark' | 'plain';

@Component({
    imports: [StatusBadgeComponent],
    template: `
        <app-status-badge
            label="Waiting for User"
            [icon]="icon()"
            [collapseOnOverflow]="collapseOnOverflow()"
            [truncate]="truncate()"
        >
            @if (projected() === 'status-mark') {
                <span class="status-badge-mark"></span>
            } @else if (projected() === 'plain') {
                <span class="decoration"></span>
            }
        </app-status-badge>
    `,
})
class StatusBadgeHostComponent {
    readonly icon = signal<string | null>(null);
    readonly collapseOnOverflow = signal(false);
    readonly truncate = signal(false);
    readonly projected = signal<ProjectedMark>('none');
}

// A consumer that puts its own hint on the badge, as the flow header's save status does.
@Component({
    imports: [StatusBadgeComponent, MatTooltip],
    template: `<app-status-badge
        label="Waiting for User"
        matTooltip="All changes saved"
        [truncate]="true"
    />`,
})
class StatusBadgeWithOwnTooltipComponent {}

describe('StatusBadgeComponent', () => {
    // jsdom has no ResizeObserver for the collapsing badge and the overflow tooltip to watch widths with.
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
    afterEach(() => {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
    });

    const nextFrame = (): Promise<void> => new Promise((resolve) => requestAnimationFrame(() => resolve()));

    function renderHost(changes: (host: StatusBadgeHostComponent) => void): ComponentFixture<StatusBadgeHostComponent> {
        const fixture = TestBed.createComponent(StatusBadgeHostComponent);
        changes(fixture.componentInstance);
        fixture.detectChanges();
        return fixture;
    }

    function labelTooltip(fixture: ComponentFixture<unknown>): MatTooltip | null {
        return fixture.debugElement
            .query(By.css('.status-badge__label'))
            .injector.get(MatTooltip, null, { self: true });
    }

    it.each<[string, string | null, ProjectedMark, boolean, boolean]>([
        ['collapses to its icon', 'play', 'none', true, true],
        ['collapses to a projected status mark when it has no icon', null, 'status-mark', true, true],
        ['keeps its label when nothing would be left to show', null, 'plain', true, false],
        ['keeps its label when not asked to collapse', 'play', 'none', false, false],
    ])('with an overflowing label, %s', async (_case, icon, projected, collapseOnOverflow, collapsed) => {
        // jsdom has no layout: a label taller than its box reads as overflowing.
        vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(40);
        vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(20);
        const fixture = renderHost((host) => {
            host.icon.set(icon);
            host.projected.set(projected);
            host.collapseOnOverflow.set(collapseOnOverflow);
        });
        await nextFrame();

        const badge = (fixture.nativeElement as HTMLElement).querySelector('.status-badge')!;
        expect(badge.classList.contains('status-badge--icon-only')).toBe(collapsed);
    });

    it.each([
        ['shows the whole label in a tooltip while it is cut', 200, false],
        ['has no tooltip while the whole label fits', 100, true],
    ])('a truncating badge %s', async (_case, scrollWidth, tooltipDisabled) => {
        vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(scrollWidth);
        vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(100);
        const fixture = renderHost((host) => host.truncate.set(true));
        await nextFrame();

        const tooltip = labelTooltip(fixture);
        expect(tooltip?.message).toBe('Waiting for User');
        expect(tooltip?.disabled).toBe(tooltipDisabled);
    });

    it('gives the label no tooltip of its own when the badge does not truncate', () => {
        expect(labelTooltip(renderHost((host) => host.truncate.set(false)))).toBeNull();
    });

    describe('as a marker', () => {
        function renderBadge(variant: 'marker' | 'chip'): HTMLElement {
            const fixture = TestBed.createComponent(StatusBadgeComponent);
            fixture.componentRef.setInput('label', 'In progress');
            fixture.componentRef.setInput('icon', 'headset-outline');
            fixture.componentRef.setInput('variant', variant);
            fixture.detectChanges();
            return fixture.nativeElement as HTMLElement;
        }

        it.each([
            // A marker sits on something else (an avatar): its label is only its accessible name.
            ['marker', 'img', 'In progress'],
            ['chip', null, null],
        ] as const)('a %s badge has role %s and accessible name %s', (variant, role, name) => {
            const host = renderBadge(variant);

            expect(host.getAttribute('role')).toBe(role);
            expect(host.getAttribute('aria-label')).toBe(name);
        });
    });

    it('leaves the hint to the host when the host has a tooltip of its own', () => {
        const fixture = TestBed.createComponent(StatusBadgeWithOwnTooltipComponent);
        fixture.detectChanges();

        expect(labelTooltip(fixture)).toBeNull();
    });
});
