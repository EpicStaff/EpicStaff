import { DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

let nextId = 0;

@Component({
    selector: 'app-dashboard-dialog',
    imports: [AppSvgIconComponent, MatTooltip],
    templateUrl: './dashboard-dialog.component.html',
    styleUrls: ['./dashboard-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardDialogComponent {
    private readonly dialogRef = inject(DialogRef);

    readonly title = input.required<string>();
    readonly count = input<number | null>(null);
    readonly description = input('');

    protected readonly titleId = `dashboard-dialog-title-${nextId++}`;

    protected close(): void {
        this.dialogRef.close();
    }
}
