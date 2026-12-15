import { CurrencyPipe, DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import {
    ButtonComponent,
    FetchErrorStateComponent,
    HelpTooltipComponent,
    InputNumberComponent,
    LoadingSpinnerComponent,
    WarningNoteComponent,
} from '@shared/components';
import { extractFieldErrors, httpFailureReason, joinErrorMessages } from '@shared/utils';
import { finalize, map } from 'rxjs';

import { wasHandledByForbiddenInterceptor } from '../../../core/interceptors/forbidden-interceptor-handled.util';
import { ToastService } from '../../../services/notifications';
import { OrganizationSpend, SpendLimits, SpendPeriod } from '../models/organization-spend.model';
import { OrganizationSpendApiService } from '../services/organization-spend-api.service';

const PERIOD_LABELS: Record<SpendPeriod, string> = {
    day: 'Daily',
    week: 'Weekly',
    month: 'Monthly',
    year: 'Yearly',
};

const PERIODS = Object.keys(PERIOD_LABELS) as SpendPeriod[];

type LimitValues = Record<SpendPeriod, number | null>;

@Component({
    selector: 'app-spending-limits-tab',
    templateUrl: './spending-limits-tab.component.html',
    styleUrls: ['./spending-limits-tab.component.scss'],
    imports: [
        ReactiveFormsModule,
        CurrencyPipe,
        DatePipe,
        ButtonComponent,
        FetchErrorStateComponent,
        HelpTooltipComponent,
        InputNumberComponent,
        LoadingSpinnerComponent,
        WarningNoteComponent,
    ],
})
export class SpendingLimitsTabComponent implements OnInit {
    protected readonly spend = signal<OrganizationSpend | null>(null);
    protected readonly isLoading = signal(false);
    protected readonly loadFailed = signal(false);
    protected readonly isSaving = signal(false);
    /** The server's refusal of a limit, by period, shown under that period's field. */
    protected readonly fieldErrors = signal<Partial<Record<SpendPeriod, string>>>({});
    protected readonly rows = computed(() =>
        (this.spend()?.periods ?? []).map((period) => ({
            ...period,
            label: PERIOD_LABELS[period.period],
            lowercaseLabel: PERIOD_LABELS[period.period].toLowerCase(),
            usedPercent: Math.floor((period.used_fraction ?? 0) * 100),
        }))
    );

    protected readonly form = new FormGroup({
        day: new FormControl<number | null>(null, Validators.min(0)),
        week: new FormControl<number | null>(null, Validators.min(0)),
        month: new FormControl<number | null>(null, Validators.min(0)),
        year: new FormControl<number | null>(null, Validators.min(0)),
    });

    private readonly limitValues = toSignal(this.form.valueChanges.pipe(map(() => this.form.getRawValue())), {
        initialValue: this.form.getRawValue(),
    });
    /** By period: why its limit never applies, while a longer period's limit is lower. */
    protected readonly limitOrderWarnings = computed(() => limitOrderWarnings(this.limitValues()));

    private readonly api = inject(OrganizationSpendApiService);
    private readonly toast = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        for (const period of PERIODS) {
            this.form.controls[period].valueChanges
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe(() => this.clearFieldError(period));
        }
        this.load();
    }

    protected load(): void {
        this.isLoading.set(true);
        this.loadFailed.set(false);
        this.api
            .get()
            .pipe(
                finalize(() => this.isLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (spend) => this.apply(spend),
                error: () => this.loadFailed.set(true),
            });
    }

    protected save(): void {
        const spend = this.spend();
        if (!spend || this.isSaving() || this.form.invalid) return;
        const limits = changedLimits(spend.limits, this.form.getRawValue());
        if (Object.keys(limits).length === 0) return;

        this.fieldErrors.set({});
        this.isSaving.set(true);
        this.api
            .update({ limits })
            .pipe(
                finalize(() => this.isSaving.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (updated) => {
                    this.apply(updated);
                    this.toast.success('Spending limits saved.');
                },
                error: (error: HttpErrorResponse) => {
                    if (wasHandledByForbiddenInterceptor(error)) return;
                    const fieldErrors = extractFieldErrors(error);
                    const errorsByPeriod: Partial<Record<SpendPeriod, string>> = {};
                    const otherMessages: string[] = [];
                    for (const { attr, detail } of fieldErrors) {
                        const period = limitPeriod(attr);
                        if (period) errorsByPeriod[period] = [errorsByPeriod[period], detail].filter(Boolean).join(' ');
                        else otherMessages.push(detail);
                    }
                    this.fieldErrors.set(errorsByPeriod);
                    if (otherMessages.length > 0) {
                        this.toast.error(`Couldn't save spending limits. ${joinErrorMessages(otherMessages)}`);
                    } else if (fieldErrors.length === 0) {
                        this.toast.error(`Couldn't save spending limits. ${httpFailureReason(error)}`);
                    }
                },
            });
    }

    protected clearLimit(period: SpendPeriod): void {
        const control = this.form.controls[period];
        control.setValue(null);
        control.markAsDirty();
    }

    private clearFieldError(period: SpendPeriod): void {
        if (!this.fieldErrors()[period]) return;
        this.fieldErrors.update((errors) => {
            const remaining = { ...errors };
            delete remaining[period];
            return remaining;
        });
    }

    private apply(spend: OrganizationSpend): void {
        this.spend.set(spend);
        const values = {} as LimitValues;
        for (const period of PERIODS) {
            const limit = spend.limits[period];
            values[period] = limit === null ? null : Number(limit);
        }
        this.form.reset(values);
    }
}

/** For each period whose limit is higher than a longer period's, the warning naming the first such period. */
function limitOrderWarnings(values: LimitValues): Partial<Record<SpendPeriod, string>> {
    const warnings: Partial<Record<SpendPeriod, string>> = {};
    PERIODS.forEach((period, index) => {
        const limit = values[period];
        if (limit === null) return;
        const lowerLonger = PERIODS.slice(index + 1).find((longer) => {
            const longerLimit = values[longer];
            return longerLimit !== null && longerLimit < limit;
        });
        if (lowerLonger) {
            warnings[period] =
                `The ${PERIOD_LABELS[period].toLowerCase()} limit is higher than the ` +
                `${PERIOD_LABELS[lowerLonger].toLowerCase()} limit, so it will never apply.`;
        }
    });
    return warnings;
}

/** The periods whose field differs from the saved limit, as two-decimal strings; null for a cleared field. */
function changedLimits(saved: SpendLimits, values: LimitValues): Partial<SpendLimits> {
    const changed: Partial<SpendLimits> = {};
    for (const period of PERIODS) {
        const limit = toLimit(values[period]);
        if (limit !== saved[period]) changed[period] = limit;
    }
    return changed;
}

function toLimit(value: number | null): string | null {
    if (value === null) return null;
    const twoDecimals = value.toFixed(2);
    // More precise input goes as typed, so the server refuses it instead of it being rounded unseen.
    return Number(twoDecimals) === value ? twoDecimals : String(value);
}

/** The period an error's `attr` names (`limits.week`); null for any other field or none. */
function limitPeriod(attr: string | null): SpendPeriod | null {
    const [field, period] = attr?.split('.') ?? [];
    return field === 'limits' && PERIODS.includes(period as SpendPeriod) ? (period as SpendPeriod) : null;
}
