import { DOCUMENT } from '@angular/common';
import { Component, computed, inject, input, linkedSignal } from '@angular/core';

import { PluginStoreScreenshot } from '../../models/plugin-store.model';
import { sameOriginUrlOrNull } from '../../utils/plugin-store-display.util';

interface ShownScreenshot {
    readonly url: string;
    readonly caption: string | null;
    readonly alt: string;
}

/**
 * A Store plugin's screenshots, in the market's order, each with its caption. Only images on EpicStaff's own origin
 * are shown, where the server serves the ones it downloaded and checked; one that fails to load is left out, and
 * without any to show the section is not there at all.
 */
@Component({
    selector: 'app-market-screenshots',
    templateUrl: './market-screenshots.component.html',
    styleUrl: './market-screenshots.component.scss',
})
export class MarketScreenshotsComponent {
    readonly screenshots = input.required<PluginStoreScreenshot[]>();
    /** Names the images that have no caption: "Screenshot 2 of <plugin>". */
    readonly pluginName = input.required<string>();

    /** The addresses that failed to load; a new list tries them all again. */
    private readonly failedUrls = linkedSignal<PluginStoreScreenshot[], ReadonlySet<string>>({
        source: this.screenshots,
        computation: () => new Set(),
    });
    protected readonly shown = computed<ShownScreenshot[]>(() =>
        this.screenshots().flatMap((screenshot, index) => {
            const url = sameOriginUrlOrNull(screenshot.url, this.origin);
            if (url === null || this.failedUrls().has(url)) return [];
            const alt = screenshot.caption ?? `Screenshot ${index + 1} of ${this.pluginName()}`;
            return [{ url, caption: screenshot.caption, alt }];
        })
    );

    private readonly origin = inject(DOCUMENT).location.origin;

    protected onError(url: string): void {
        this.failedUrls.update((failed) => new Set([...failed, url]));
    }
}
