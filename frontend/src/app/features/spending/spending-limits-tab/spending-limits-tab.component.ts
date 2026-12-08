import { CurrencyPipe, DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import {
    ButtonComponent,
    FetchErrorStateComponent,
    HelpTooltipComponent,
    InputNumberComponent,
    LoadingSpinnerComponent,
    WarningNoteComponent,
} from '@shared/components';
import { finalize } from 'rxjs';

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
                    const errors = error.status === 400 ? periodErrors(error.error) : null;
                    if (errors) this.fieldErrors.set(errors);
                    else this.toast.error(serverMessage(error.error) ?? 'Failed to save spending limits.');
                },
            });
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

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** A 400 body `{"limits": {"week": ["…"]}}` as messages by period; null when no period is named. */
function periodErrors(body: unknown): Partial<Record<SpendPeriod, string>> | null {
    if (!isRecord(body) || !isRecord(body['limits'])) return null;
    const limits = body['limits'];
    const errors: Partial<Record<SpendPeriod, string>> = {};
    for (const period of PERIODS) {
        const messages = limits[period];
        if (Array.isArray(messages) && messages.length > 0) errors[period] = messages.join(' ');
    }
    return Object.keys(errors).length > 0 ? errors : null;
}

/**
 * The first message in a JSON error body that names no period: `{"detail": "…"}`, `{"limits": ["…"]}`,
 * `{"limits": {"non_field_errors": ["…"]}}` or `{"non_field_errors": ["…"]}`. Null for a non-JSON body (e.g. an HTML 500).
 */
function serverMessage(body: unknown): string | null {
    return isRecord(body) ? firstMessage(body) : null;
}

function firstMessage(value: unknown): string | null {
    if (typeof value === 'string') return value;
    const nested = Array.isArray(value) ? value : isRecord(value) ? Object.values(value) : [];
    for (const item of nested) {
        const message = firstMessage(item);
        if (message) return message;
    }
    return null;
}
