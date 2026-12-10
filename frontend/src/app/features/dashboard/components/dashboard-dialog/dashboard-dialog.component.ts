import { DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, inject, input, model, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, PaginationControlsComponent } from '@shared/components';

let nextId = 0;

@Component({
    selector: 'app-dashboard-dialog',
    imports: [AppSvgIconComponent, MatTooltip, PaginationControlsComponent],
    templateUrl: './dashboard-dialog.component.html',
    styleUrls: ['./dashboard-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardDialogComponent {
    private readonly dialogRef = inject(DialogRef);

    readonly title = input.required<string>();
    readonly count = input<number | null>(null);
    readonly description = input('');
    readonly pageSize = input<number | null>(null);
    readonly page = model(1);
    readonly canGoBack = input(false);
    readonly back = output<void>();

    protected readonly titleId = `dashboard-dialog-title-${nextId++}`;

    protected close(): void {
        this.dialogRef.close();
    }
}
