import { Directive, ElementRef, HostListener, inject } from '@angular/core';

import { SelectDropdownComponent } from './select-dropdown.component';

@Directive({
    selector: '[appSelectDropdownTrigger]',
    host: {
        '[attr.aria-controls]': 'host.isOpen() ? host.panelId : null',
    },
})
export class SelectDropdownTriggerDirective {
    readonly elementRef = inject(ElementRef<HTMLElement>);
    protected readonly host = inject(SelectDropdownComponent, { host: true });

    @HostListener('click')
    onClick(): void {
        this.host.toggle();
    }
}
