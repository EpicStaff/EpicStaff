import { ComponentFixture, TestBed } from '@angular/core/testing';

import { PluginMarketDeprecation } from '../../models/plugin-admin.model';
import { buildPluginMarketDeprecation } from '../../testing/plugin-fixtures';
import { PluginDeprecationNoticeComponent } from './plugin-deprecation-notice.component';

describe('PluginDeprecationNoticeComponent', () => {
    let fixture: ComponentFixture<PluginDeprecationNoticeComponent>;
    let element: HTMLElement;

    function render(deprecation: PluginMarketDeprecation, compact = false): void {
        fixture = TestBed.createComponent(PluginDeprecationNoticeComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('deprecation', deprecation);
        fixture.componentRef.setInput('compact', compact);
        fixture.detectChanges();
    }

    /** Material marks the element a tooltip is attached to. */
    function hasTooltip(): boolean {
        return element.querySelector('.mat-mdc-tooltip-trigger') !== null;
    }

    beforeEach(() => {
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
    });

    afterEach(() => vi.unstubAllGlobals());

    it('names the version, the market and its message', () => {
        render(buildPluginMarketDeprecation());

        expect(element.textContent?.trim()).toBe(
            'Version 0.1.0 is deprecated by Acme market: Use Weather Pro instead.'
        );
    });

    it('keeps the whole text in a compact one-line marker, for screen readers, with a tooltip for when it is cut', () => {
        render(buildPluginMarketDeprecation(), true);

        expect(element.textContent?.trim()).toBe(
            'Version 0.1.0 is deprecated by Acme market: Use Weather Pro instead.'
        );
        expect(hasTooltip()).toBe(true);
    });

    it('has no tooltip in its full box, where the whole text shows', () => {
        render(buildPluginMarketDeprecation());

        expect(hasTooltip()).toBe(false);
    });

    it("shows the market's words as text, never as markup or a link", () => {
        render(
            buildPluginMarketDeprecation({
                market_name: '<b>Acme</b>',
                message: 'Read <a href="https://evil.example">this</a> <img src=x onerror=alert(1)>',
            })
        );

        expect(element.querySelector('a, b, img')).toBeNull();
        expect(element.textContent?.trim()).toBe(
            'Version 0.1.0 is deprecated by <b>Acme</b>: Read <a href="https://evil.example">this</a> ' +
                '<img src=x onerror=alert(1)>'
        );
    });
});
