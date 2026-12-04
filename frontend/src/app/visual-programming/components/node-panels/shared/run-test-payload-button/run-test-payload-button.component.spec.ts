import { TestBed } from '@angular/core/testing';

import { RunTestPayloadButtonComponent } from './run-test-payload-button.component';

describe('RunTestPayloadButtonComponent', () => {
    it.each([
        { case: 'runs on click while enabled', disabledReason: null, runs: 1 },
        { case: 'ignores clicks while disabled', disabledReason: 'Fix the test payload JSON to run', runs: 0 },
    ])('$case', ({ disabledReason, runs }) => {
        const fixture = TestBed.createComponent(RunTestPayloadButtonComponent);
        const run = vi.fn<() => void>();
        fixture.componentInstance.run.subscribe(run);
        if (disabledReason) fixture.componentRef.setInput('disabledReason', disabledReason);
        fixture.detectChanges();

        (fixture.nativeElement.querySelector('button') as HTMLButtonElement).click();

        expect(run).toHaveBeenCalledTimes(runs);
    });
});
