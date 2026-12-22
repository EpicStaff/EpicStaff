import { computed, Directive, ElementRef, inject, input } from '@angular/core';

import { AgentsPageStore } from '../../../../services/agents-page-store.service';
import { ExplorerToolsStore } from '../../../../services/explorer-tools-store.service';

/** What keeps the selection on a click: the rows themselves, menus and their triggers, overlays, section actions. */
const KEEPS_SELECTION =
    '[data-multiselect-row], app-explorer-context-menu, [aria-haspopup], app-section-header .header__action';

/** Where typing or another layer owns Escape. */
const OWNS_ESCAPE = 'input, textarea, select, [contenteditable="true"], .monaco-editor';

/**
 * Clears the explorer's multi-selections (agents, shared surfaces, tools) on a click anywhere but a selectable row
 * or a control that acts on the selection, and on Escape (not while typing or when a menu or dialog took it).
 * Ctrl/Cmd/Shift clicks keep it. `escapeScope`: 'document' for a whole page; 'host' when the explorer sits in a
 * dialog, so Escape with a selection clears it (and stops there) and an Escape without one still closes the dialog.
 */
@Directive({
    selector: '[appExplorerSelectionClearing]',
    host: {
        '(document:click)': 'onDocumentClick($event)',
        '(document:keydown.escape)': 'onDocumentEscape($event)',
        '(keydown.escape)': 'onHostEscape($event)',
    },
})
export class ExplorerSelectionClearingDirective {
    readonly escapeScope = input<'document' | 'host'>('document', { alias: 'appExplorerSelectionClearing' });

    private readonly host: HTMLElement = inject(ElementRef).nativeElement;
    private readonly store = inject(AgentsPageStore);
    private readonly tools = inject(ExplorerToolsStore);
    private readonly hasSelection = computed(
        () =>
            this.store.agentMultiSelection.keys().size > 0 ||
            this.store.surfaceMultiSelection.keys().size > 0 ||
            this.tools.selectedTools().length > 0
    );

    protected onDocumentClick(event: MouseEvent): void {
        if (event.ctrlKey || event.metaKey || event.shiftKey) return;
        const target = event.target as Element | null;
        if (!target?.isConnected) return;
        if (!target.closest(KEEPS_SELECTION) && !this.inOtherOverlay(target)) this.clear();
    }

    protected onDocumentEscape(event: Event): void {
        if (this.escapeScope() !== 'document' || event.defaultPrevented) return;
        if (this.ownsEscape(event.target as HTMLElement | null)) return;
        this.clear();
    }

    /** In a dialog: Escape with a selection only clears it; the next Escape reaches the dialog. */
    protected onHostEscape(event: Event): void {
        if (this.escapeScope() !== 'host' || event.defaultPrevented || !this.hasSelection()) return;
        if (this.ownsEscape(event.target as HTMLElement | null)) return;
        event.preventDefault();
        event.stopPropagation();
        this.clear();
    }

    /** A menu, popover or dialog other than the one this explorer sits in (the browser lives in a dialog's overlay). */
    private inOtherOverlay(target: Element): boolean {
        if (!target.closest('.cdk-overlay-container')) return false;
        return !target.closest('.cdk-overlay-pane')?.contains(this.host);
    }

    private ownsEscape(target: HTMLElement | null): boolean {
        return !!target && (!!target.closest(OWNS_ESCAPE) || this.inOtherOverlay(target));
    }

    private clear(): void {
        this.store.agentMultiSelection.clear();
        this.store.surfaceMultiSelection.clear();
        this.tools.clearMultiSelection();
    }
}
