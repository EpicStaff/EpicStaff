import { ChangeDetectionStrategy, Component, input, model, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { DialogShellComponent, PaginationControlsComponent } from '@shared/components';

/** Frame of the dashboard's "view all" dialogs: a large shell with a Back arrow, a count and pagination. */
@Component({
    selector: 'app-dashboard-dialog',
    imports: [DialogShellComponent, MatTooltip, PaginationControlsComponent],
    templateUrl: './dashboard-dialog.component.html',
    styleUrls: ['./dashboard-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardDialogComponent {
    readonly title = input.required<string>();
    readonly count = input<number | null>(null);
    readonly description = input('');
    readonly pageSize = input<number | null>(null);
    readonly page = model(1);
    readonly canGoBack = input(false);
    readonly back = output<void>();
}
