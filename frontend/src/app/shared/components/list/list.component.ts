import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, ContentChild, input, TemplateRef } from '@angular/core';

@Component({
    selector: 'app-list',
    templateUrl: './list.component.html',
    styleUrls: ['./list.component.scss'],
    imports: [NgTemplateOutlet],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ListComponent<T> {
    items = input.required<T[]>();
    width = input<string | null>(null);
    emptyTitle = input<string | null>(null);
    emptyDescription = input<string | null>(null);
    /** Zebra rows; turn off when rows paint their own state backgrounds. */
    striped = input<boolean>(true);
    scrollbarGutterStable = input<boolean>(true);
    trackBy = input<(index: number, item: T) => unknown>((index) => index);

    @ContentChild(TemplateRef)
    rowTemplate!: TemplateRef<{
        $implicit: T;
        index: number;
    }>;

    protected trackItem = (index: number, item: T): unknown => this.trackBy()(index, item);
}
