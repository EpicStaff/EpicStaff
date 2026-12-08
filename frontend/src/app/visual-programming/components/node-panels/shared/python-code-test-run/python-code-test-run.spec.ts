import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import {
    PollEvent,
    PythonCodeResult,
    PythonCodeRunService,
    RunPythonCodeRequest,
} from '../../../../services/python-code-run.service';
import { parseTestInputValues, PythonCodeTestRun } from './python-code-test-run';

const REQUEST: RunPythonCodeRequest = {
    target: { type: 'webhook_trigger_node', id: 21 },
    variables: { trigger_payload: { order: 1 } },
};
/** The stored code's execution timeout, in seconds. */
const EXECUTION_TIMEOUT_SECONDS = 90;

describe('PythonCodeTestRun', () => {
    let start$: Subject<{ execution_id: string }>;
    let poll$: Subject<PollEvent>;
    let service: { runPythonCode: ReturnType<typeof vi.fn>; pollResultWithEvents: ReturnType<typeof vi.fn> };
    let codeRun: PythonCodeTestRun;

    beforeEach(() => {
        start$ = new Subject();
        poll$ = new Subject();
        service = {
            runPythonCode: vi.fn(() => start$),
            pollResultWithEvents: vi.fn(() => poll$),
        };
        TestBed.configureTestingModule({ providers: [{ provide: PythonCodeRunService, useValue: service }] });
        codeRun = TestBed.runInInjectionContext(() => new PythonCodeTestRun());
    });

    it("sends the request as is, polls against the stored code's timeout and ends with the result", () => {
        codeRun.run(REQUEST, EXECUTION_TIMEOUT_SECONDS);
        start$.next({ execution_id: 'exec-1' });
        const completed: PythonCodeResult = {
            execution_id: 'exec-1',
            status: 'completed',
            result_data: '{"ok": true}',
            returncode: 0,
            stderr: '',
            stdout: '',
        };
        poll$.next({ type: 'result', data: completed });

        expect(service.runPythonCode).toHaveBeenCalledWith({
            target: { type: 'webhook_trigger_node', id: 21 },
            variables: { trigger_payload: { order: 1 } },
        });
        expect(service.pollResultWithEvents).toHaveBeenCalledWith('exec-1', 90);
        expect(codeRun.result()).toEqual(completed);
        expect(codeRun.status()).toBe('done');
    });

    it('ends a failed run in error', () => {
        codeRun.run(REQUEST, EXECUTION_TIMEOUT_SECONDS);
        start$.next({ execution_id: 'exec-1' });
        poll$.next({
            type: 'result',
            data: {
                execution_id: 'exec-1',
                status: 'error',
                result_data: null,
                returncode: 1,
                stderr: 'Traceback',
                stdout: '',
            },
        });

        expect(codeRun.status()).toBe('error');
        expect(codeRun.isRunning()).toBe(false);
    });

    it("keeps the server's message of a refused run instead of the HTTP status line", () => {
        const message = 'This run uses resources of the plugin "Weather", which is suspended in this organization.';
        codeRun.run(REQUEST, EXECUTION_TIMEOUT_SECONDS);
        start$.error(
            new HttpErrorResponse({
                status: 409,
                url: '/run-python-code/',
                error: {
                    type: 'client_error',
                    errors: [
                        {
                            code: 'plugin_suspended',
                            detail: message,
                            attr: null,
                            context: {
                                plugin: { identifier: 'weather', name: 'Weather' },
                                organization: { id: 3 },
                            },
                        },
                    ],
                },
            })
        );

        expect(codeRun.error()).toBe(message);
        expect(codeRun.status()).toBe('error');
        expect(codeRun.isRunning()).toBe(false);
    });

    it('ignores a run while one is in flight', () => {
        codeRun.run(REQUEST, EXECUTION_TIMEOUT_SECONDS);
        codeRun.run({ target: { type: 'python_node', id: 6 }, variables: {} }, EXECUTION_TIMEOUT_SECONDS);

        expect(service.runPythonCode).toHaveBeenCalledTimes(1);
    });

    it('reset stops a run in flight, so its late answer is never polled, and allows a new run', () => {
        codeRun.run(REQUEST, EXECUTION_TIMEOUT_SECONDS);

        codeRun.reset();
        start$.next({ execution_id: 'exec-1' });

        expect(service.pollResultWithEvents).not.toHaveBeenCalled();
        expect(codeRun.isRunning()).toBe(false);
        expect(codeRun.status()).toBe('idle');

        codeRun.run(REQUEST, EXECUTION_TIMEOUT_SECONDS);
        expect(service.runPythonCode).toHaveBeenCalledTimes(2);
    });
});

describe('parseTestInputValues', () => {
    it('parses JSON values and keeps any other text as a string', () => {
        expect(parseTestInputValues({ count: '3', flags: '[true]', name: 'Ada', quoted: '"x"' })).toEqual({
            count: 3,
            flags: [true],
            name: 'Ada',
            quoted: 'x',
        });
    });
});
