/** The units the panel's Wait for offers, largest first. */
export type HumanApprovalWaitUnit = 'days' | 'hours' | 'minutes';

const HUMAN_APPROVAL_WAIT_UNIT_SECONDS: Readonly<Record<HumanApprovalWaitUnit, number>> = {
    days: 86_400,
    hours: 3_600,
    minutes: 60,
};

/** The backend's limits for `timeout_seconds`: 1 minute to 30 days. */
const HUMAN_APPROVAL_WAIT_MIN_SECONDS = 60;
const HUMAN_APPROVAL_WAIT_MAX_SECONDS = 2_592_000;

/** What the timeout starts with when it is turned on. */
export const HUMAN_APPROVAL_DEFAULT_WAIT = { amount: 1, unit: 'hours' } as const;

export interface HumanApprovalWait {
    amount: number;
    unit: HumanApprovalWaitUnit;
}

const UNITS_LARGEST_FIRST: readonly HumanApprovalWaitUnit[] = ['days', 'hours', 'minutes'];

/** Seconds in the largest unit that divides them exactly: 5400 → 90 minutes, 7200 → 2 hours. */
export function splitWaitSeconds(seconds: number): HumanApprovalWait {
    const unit =
        UNITS_LARGEST_FIRST.find((candidate) => seconds % HUMAN_APPROVAL_WAIT_UNIT_SECONDS[candidate] === 0) ??
        'minutes';
    return { amount: seconds / HUMAN_APPROVAL_WAIT_UNIT_SECONDS[unit], unit };
}

/** The wait in whole seconds; `null` when no amount is entered. */
export function waitSeconds(amount: number | null, unit: HumanApprovalWaitUnit): number | null {
    if (amount === null || !Number.isFinite(amount)) return null;
    return Math.round(amount * HUMAN_APPROVAL_WAIT_UNIT_SECONDS[unit]);
}

export function isWaitInRange(seconds: number | null): boolean {
    return seconds !== null && seconds >= HUMAN_APPROVAL_WAIT_MIN_SECONDS && seconds <= HUMAN_APPROVAL_WAIT_MAX_SECONDS;
}

/** A stored wait as text: `5400` → `90 minutes`, `86400` → `1 day`. */
export function formatWaitSeconds(seconds: number): string {
    const { amount, unit } = splitWaitSeconds(seconds);
    return `${amount} ${amount === 1 ? unit.slice(0, -1) : unit}`;
}
