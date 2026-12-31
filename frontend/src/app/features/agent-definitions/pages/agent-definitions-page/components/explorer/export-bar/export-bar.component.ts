import { Component, DestroyRef, DOCUMENT, ElementRef, inject, input, output } from '@angular/core';
import { ButtonComponent } from '@shared/components';

/** The bar over a section's rows while they are ticked for export (Agents, Tools). */
@Component({
    selector: 'app-export-bar',
    imports: [ButtonComponent],
    templateUrl: './export-bar.component.html',
    styleUrls: ['./export-bar.component.scss'],
})
export class ExportBarComponent {
    readonly count = input.required<number>();
    readonly allSelected = input.required<boolean>();
    /** Why Export is off for the ticked rows (some of them the user may not export); null when it is not. */
    readonly denialReason = input<string | null>(null);

    readonly cancelled = output<void>();
    readonly toggleAll = output<void>();
    readonly confirmed = output<void>();

    private readonly document = inject(DOCUMENT);
    private readonly host: HTMLElement = inject(ElementRef).nativeElement;

    constructor() {
        // The section's ⋮ has the focus when its "Export…" shows the bar. The pressed button goes away with the bar,
        // so the focus returns there, unless the user has moved it elsewhere.
        const opener = this.document.activeElement as HTMLElement | null;
        inject(DestroyRef).onDestroy(() => {
            const active = this.document.activeElement;
            if (!active || active === this.document.body || this.host.contains(active)) opener?.focus();
        });
    }
}
