import { Subject, throwError } from 'rxjs';

import { SerialSaveQueue } from './serial-save-queue';

describe('SerialSaveQueue', () => {
    it('builds each task only after the one before it completed, so it reads the state that one left', () => {
        const queue = new SerialSaveQueue();
        const first = new Subject<void>();
        let version = 1;
        const sentWith: number[] = [];

        queue.run(() => (sentWith.push(version), first)).subscribe({ complete: () => (version = 2) });
        queue.run(() => (sentWith.push(version), new Subject<void>())).subscribe();
        expect(sentWith).toEqual([1]);

        first.complete();
        expect(sentWith).toEqual([1, 2]);
    });

    it('releases the next task when a task errors', () => {
        const queue = new SerialSaveQueue();
        const started: string[] = [];

        queue.run(() => throwError(() => new Error('boom'))).subscribe({ error: () => undefined });
        queue.run(() => (started.push('after'), new Subject<void>())).subscribe();

        expect(started).toEqual(['after']);
    });

    it('drops an unsubscribed waiting task and starts the next one when the running task is unsubscribed', () => {
        const queue = new SerialSaveQueue();
        const started: string[] = [];

        const running = queue.run(() => new Subject<void>()).subscribe();
        const waiting = queue.run(() => (started.push('dropped'), new Subject<void>())).subscribe();
        queue.run(() => (started.push('kept'), new Subject<void>())).subscribe();

        waiting.unsubscribe();
        expect(started).toEqual([]);

        running.unsubscribe();
        expect(started).toEqual(['kept']);
    });
});
