import { TEST_EXECUTION_TIMEOUT_LIMITS } from '../../services/execution-timeout-limits/execution-timeout-limits.testing';
import { ExecutionTimeoutFormField, MAX_STORABLE_SECONDS } from './execution-timeout-form-field';

describe('ExecutionTimeoutFormField', () => {
    it('keeps an edit that lands on the default, already when the control reports the change', () => {
        const field = new ExecutionTimeoutFormField(undefined, TEST_EXECUTION_TIMEOUT_LIMITS);
        const seen: (number | undefined)[] = [];
        field.control.valueChanges.subscribe(() => seen.push(field.value));

        field.edit(120);

        expect(seen).toEqual([120]);
        expect(field.value).toBe(120);
    });

    it('caps an edit and a step only at what the backend can store when there is no maximum', () => {
        const field = new ExecutionTimeoutFormField(90, { ...TEST_EXECUTION_TIMEOUT_LIMITS, maxSeconds: null });

        field.edit(1_000_000);
        expect(field.value).toBe(1_000_000);

        field.edit(MAX_STORABLE_SECONDS + 1);
        expect(field.value).toBe(MAX_STORABLE_SECONDS);

        field.edit(MAX_STORABLE_SECONDS - 10);
        field.step(30);
        expect(field.value).toBe(MAX_STORABLE_SECONDS);
    });
});
