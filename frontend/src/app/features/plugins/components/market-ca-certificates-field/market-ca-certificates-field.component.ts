import { Component, computed, ElementRef, input, viewChild } from '@angular/core';
import { FormControl, ReactiveFormsModule } from '@angular/forms';

/**
 * The field the CA certificates of a market on the internal network are pasted into: a plain-text area the browser
 * neither corrects nor spell-checks, what the certificates are for and, under it, what the server found wrong with
 * them. The PEM stays in the parent's form control.
 */
@Component({
    selector: 'app-market-ca-certificates-field',
    imports: [ReactiveFormsModule],
    templateUrl: './market-ca-certificates-field.component.html',
    styleUrl: './market-ca-certificates-field.component.scss',
})
export class MarketCaCertificatesFieldComponent {
    readonly control = input.required<FormControl<string>>();
    /** Unique in the page: the textarea's id, and the base of its hint's and problem's ids. */
    readonly inputId = input.required<string>();
    readonly label = input.required<string>();
    /** What the server found wrong with the certificates; `null` while nothing is. */
    readonly problem = input<string | null>(null);

    private readonly textarea = viewChild.required<ElementRef<HTMLTextAreaElement>>('textarea');

    protected readonly hintId = computed(() => `${this.inputId()}-hint`);
    protected readonly problemId = computed(() => `${this.inputId()}-problem`);
    protected readonly describedBy = computed(() =>
        this.problem() ? `${this.hintId()} ${this.problemId()}` : this.hintId()
    );

    protected readonly placeholder = '-----BEGIN CERTIFICATE-----\n…\n-----END CERTIFICATE-----';

    focus(): void {
        this.textarea().nativeElement.focus();
    }
}
