export type HumanApprovalWaitUnit = 'days' | 'hours' | 'minutes';

export const WAIT_UNIT_SECONDS: Readonly<Record<HumanApprovalWaitUnit, number>> = {
    days: 86_400,
    hours: 3_600,
    minutes: 60,
};

/** The backend's longest `timeout_seconds`: 30 days. */
export const HUMAN_APPROVAL_WAIT_MAX_SECONDS = 2_592_000;

const UNITS_LARGEST_FIRST: readonly HumanApprovalWaitUnit[] = ['days', 'hours', 'minutes'];

/** The largest unit that divides a stored wait exactly: `259200` → days, `5400` → minutes. */
export function largestWaitUnit(seconds: number): HumanApprovalWaitUnit {
    return UNITS_LARGEST_FIRST.find((unit) => seconds % WAIT_UNIT_SECONDS[unit] === 0) ?? 'minutes';
}

/** A stored wait as text, in the largest unit that divides it exactly: `5400` → `90 minutes`, `86400` → `1 day`. */
export function formatWaitSeconds(seconds: number): string {
    const unit = largestWaitUnit(seconds);
    const amount = seconds / WAIT_UNIT_SECONDS[unit];
    return `${amount} ${amount === 1 ? unit.slice(0, -1) : unit}`;
}
