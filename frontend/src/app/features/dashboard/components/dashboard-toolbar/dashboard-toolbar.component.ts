import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonComponent, DatePickerComponent, IconButtonComponent } from '@shared/components';

import { DashboardExportService } from '../../services/dashboard-export.service';
import { DashboardFiltersService } from '../../services/dashboard-filters.service';
import {
    isPermittedDate,
    maxPermittedDate,
    MIN_PERMITTED_DATE,
    parsePickerDate,
    toPickerDate,
} from '../../utils/dashboard-range.util';

const CALENDAR_MIN_WIDTH = 260;

@Component({
    selector: 'app-dashboard-toolbar',
    imports: [ButtonComponent, IconButtonComponent, DatePickerComponent, FormsModule],
    templateUrl: './dashboard-toolbar.component.html',
    styleUrls: ['./dashboard-toolbar.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardToolbarComponent {
    protected readonly filtersService = inject(DashboardFiltersService);
    protected readonly exportService = inject(DashboardExportService);

    protected readonly filters = this.filtersService.filters;
    protected readonly calendarMinWidth = CALENDAR_MIN_WIDTH;
    protected readonly toPickerDate = toPickerDate;
    protected readonly minDate = toPickerDate(MIN_PERMITTED_DATE);

    protected maxDate(): string {
        return toPickerDate(maxPermittedDate());
    }

    protected onFromChange(value: string): void {
        const from = parsePickerDate(value);
        if (!from || !isPermittedDate(from)) return;
        const { to } = this.filters();
        this.filtersService.setRange({ from, to: from > to ? from : to });
    }

    protected onToChange(value: string): void {
        const to = parsePickerDate(value);
        if (!to || !isPermittedDate(to)) return;
        const { from } = this.filters();
        this.filtersService.setRange({ from: to < from ? to : from, to });
    }
}
