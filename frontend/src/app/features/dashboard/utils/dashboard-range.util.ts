import { DashboardPeriodUnit } from '../models/dashboard-filters.model';

export interface DashboardRange {
    from: Date;
    to: Date;
}

const DAY_MS = 24 * 60 * 60 * 1000;
const MAX_DAYS_BY_DAY = 62;
const MAX_MONTHS_BY_MONTH = 36;

export const MIN_PERMITTED_DATE = new Date(Date.UTC(2000, 0, 1));

/**
 * Latest permitted date, as a UTC midnight. It is the later of today in UTC and the user's local calendar day,
 * so neither the default range (UTC today) nor the calendar's highlighted "today" (local) is ever refused.
 * Computed on every call: the page stays open over midnight.
 */
export function maxPermittedDate(): Date {
    const now = new Date();
    const localDay = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
    return new Date(Math.max(todayUtc().getTime(), localDay));
}

export function isPermittedDate(date: Date): boolean {
    return date >= MIN_PERMITTED_DATE && date <= maxPermittedDate();
}

export function rangeDays({ from, to }: DashboardRange): number {
    return Math.round((to.getTime() - from.getTime()) / DAY_MS) + 1;
}

export function toPeriodUnit(range: DashboardRange): DashboardPeriodUnit {
    if (rangeDays(range) <= MAX_DAYS_BY_DAY) return DashboardPeriodUnit.Day;
    const months =
        (range.to.getUTCFullYear() - range.from.getUTCFullYear()) * 12 +
        range.to.getUTCMonth() -
        range.from.getUTCMonth() +
        1;
    return months <= MAX_MONTHS_BY_MONTH ? DashboardPeriodUnit.Month : DashboardPeriodUnit.Year;
}

export function lastDays(days: number, to = todayUtc()): DashboardRange {
    return { from: new Date(to.getTime() - (days - 1) * DAY_MS), to };
}

export function toPreviousRange(range: DashboardRange): DashboardRange {
    return lastDays(rangeDays(range), new Date(range.from.getTime() - DAY_MS));
}

export function previousPeriodLabel(range: DashboardRange): string {
    const { from, to } = toPreviousRange(range);
    const withYear = from.getUTCFullYear() !== todayUtc().getUTCFullYear();
    const format = (date: Date) =>
        date.toLocaleDateString('en-US', {
            month: 'short',
            day: 'numeric',
            year: withYear ? 'numeric' : undefined,
            timeZone: 'UTC',
        });
    return from.getTime() === to.getTime() ? `vs ${format(from)}` : `vs ${format(from)} – ${format(to)}`;
}

export function toIsoDate(date: Date): string {
    return date.toISOString().slice(0, 10);
}

export function parseIsoDate(value: string | null): Date | null {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value ?? '');
    return match ? toUtcDate(Number(match[1]), Number(match[2]), Number(match[3])) : null;
}

export function toPickerDate(date: Date): string {
    const day = String(date.getUTCDate()).padStart(2, '0');
    const month = String(date.getUTCMonth() + 1).padStart(2, '0');
    return `${day}.${month}.${date.getUTCFullYear()}`;
}

export function parsePickerDate(value: string): Date | null {
    const match = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(value);
    return match ? toUtcDate(Number(match[3]), Number(match[2]), Number(match[1])) : null;
}

function toUtcDate(year: number, month: number, day: number): Date | null {
    const date = new Date(Date.UTC(year, month - 1, day));
    return date.getUTCMonth() === month - 1 && date.getUTCDate() === day ? date : null;
}

function todayUtc(): Date {
    const now = new Date();
    return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
}

const PERIOD_FORMATS: Record<DashboardPeriodUnit, Intl.DateTimeFormatOptions> = {
    [DashboardPeriodUnit.Day]: { month: 'short', day: 'numeric' },
    [DashboardPeriodUnit.Month]: { month: 'short', year: 'numeric' },
    [DashboardPeriodUnit.Year]: { year: 'numeric' },
};

export function formatPeriod(period: string, unit: DashboardPeriodUnit): string {
    return new Date(period).toLocaleDateString('en-US', { ...PERIOD_FORMATS[unit], timeZone: 'UTC' });
}
