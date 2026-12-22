import { Component, computed, ElementRef, input, viewChild } from '@angular/core';
import { FormControl, ReactiveFormsModule } from '@angular/forms';

/**
 * The field a market read token is typed or pasted into: a password input that the browser neither fills, corrects
 * nor spell-checks, the hint the parent gives and, under it, what is wrong with the token. The token stays in the
 * parent's form control; the problem comes from `watchReadTokenField` on the same control.
 */
@Component({
    selector: 'app-market-read-token-field',
    imports: [ReactiveFormsModule],
    templateUrl: './market-read-token-field.component.html',
    styleUrl: './market-read-token-field.component.scss',
})
export class MarketReadTokenFieldComponent {
    readonly control = input.required<FormControl<string>>();
    /** Unique in the page: the input's id, and the base of its hint's and problem's ids. */
    readonly inputId = input.required<string>();
    readonly label = input.required<string>();
    readonly hint = input<string | null>(null);
    /** What is wrong with the token typed; `null` while nothing is, or nothing is typed. */
    readonly problem = input<string | null>(null);

    private readonly tokenInput = viewChild.required<ElementRef<HTMLInputElement>>('tokenInput');

    protected readonly hintId = computed(() => `${this.inputId()}-hint`);
    protected readonly problemId = computed(() => `${this.inputId()}-problem`);
    protected readonly describedBy = computed(() => {
        const ids = [this.hint() ? this.hintId() : null, this.problem() ? this.problemId() : null];
        return ids.filter((id) => id !== null).join(' ') || null;
    });

    focus(): void {
        this.tokenInput().nativeElement.focus();
    }
}
