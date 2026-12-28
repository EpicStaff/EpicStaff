import { NgClass } from '@angular/common';
import {
    AfterViewInit,
    ChangeDetectionStrategy,
    Component,
    ElementRef,
    EventEmitter,
    inject,
    Input,
    input,
    Output,
} from '@angular/core';

@Component({
    selector: 'app-tab-button',
    templateUrl: './tab-button.component.html',
    styleUrls: ['./tab-button.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [NgClass],
})
export class TabButtonComponent implements AfterViewInit {
    // `bar`: a 40px tab that fills a toolbar band, so the active underline sits on the band's bottom border.
    @Input() mod: 'sm' | 'md' | 'bar' = 'md';
    @Input() active: boolean = false;
    @Input() disabled: boolean = false;
    readonly describedBy = input<string | null>(null);
    readonly autofocus = input<boolean>(false);
    @Output() action = new EventEmitter<Event>();

    private readonly hostElement = inject<ElementRef<HTMLElement>>(ElementRef);

    ngAfterViewInit(): void {
        if (this.autofocus() && !this.disabled) {
            queueMicrotask(() => {
                this.hostElement.nativeElement.querySelector<HTMLButtonElement>('button')?.focus();
            });
        }
    }

    onAction(event: Event) {
        if (!this.disabled) {
            this.action.emit(event);
        }
    }
}
