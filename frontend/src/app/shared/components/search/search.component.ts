import { CommonModule } from '@angular/common';
import { ChangeDetectionStrategy, Component, ElementRef, input, linkedSignal, model, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';

@Component({
    selector: 'app-search',
    imports: [CommonModule, AppSvgIconComponent, FormsModule, MatTooltipModule],
    templateUrl: './search.component.html',
    styleUrls: ['./search.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SearchComponent {
    width = input<string>('100%');
    mod = input<'default' | 'small'>('default');
    /**
     * `toolbar`: the list-page toolbar look: the 10px radius, the dim outline and icon,
     * the icon 16px in and 16px before the text. For the 12px glyph of the design, pair it with `iconSize="16px"`.
     */
    appearance = input<'default' | 'toolbar'>('default');
    placeholder = input<string>('Search...');
    icon = input<string>('search');
    iconSize = input<string>('1.1rem');
    /** The field's accessible name where no visible label names it; the placeholder is only a hint. */
    ariaLabel = input<string | null>(null);
    /** Longest term the field accepts; null leaves it unlimited. */
    maxLength = input<number | null>(null);
    /** What can be searched, when a short placeholder does not say: a tooltip on the field, read out as its description. */
    hint = input<string>('');
    /** The trimmed text, so spaces typed around it alone never change the term. */
    searchTerm = model<string>('');

    /**
     * What the field shows: exactly what was typed. A term set from outside (the clear button, a parent's reset or
     * a URL) replaces it, unless it is the trimmed typed text itself.
     */
    protected readonly fieldText = linkedSignal<string, string>({
        source: this.searchTerm,
        computation: (term, previous) => (previous && previous.value.trim() === term ? previous.value : term),
    });

    private readonly inputElement = viewChild.required<ElementRef<HTMLInputElement>>('searchInput');

    onFieldTextChange(text: string): void {
        this.fieldText.set(text);
        this.searchTerm.set(text.trim());
    }

    clearSearch(): void {
        this.fieldText.set('');
        this.searchTerm.set('');
        // The clear button disappears with the text: keep the focus in the field rather than drop it on the page.
        this.inputElement().nativeElement.focus();
    }
}
