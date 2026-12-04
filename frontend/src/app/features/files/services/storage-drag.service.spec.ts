import { TestBed } from '@angular/core/testing';

import { StorageItem } from '../models/storage.models';
import { StorageDragService } from './storage-drag.service';

const fileA: StorageItem = { id: 1, name: 'a.txt', path: 'a.txt', type: 'file' };

describe('StorageDragService', () => {
    let service: StorageDragService;

    beforeEach(() => {
        service = TestBed.inject(StorageDragService);
    });

    afterEach(() => service.end());

    describe('safety net for a lost dragend', () => {
        function pointerMove(init: { isPrimary: boolean; buttons: number }): Event {
            return Object.assign(new Event('pointermove'), init);
        }

        it.each([
            {
                label: 'a primary pointermove with no button held',
                event: () => pointerMove({ isPrimary: true, buttons: 0 }),
                ends: true,
            },
            { label: 'a mousedown', event: () => new Event('mousedown'), ends: true },
            {
                label: 'a pointermove with a button still held',
                event: () => pointerMove({ isPrimary: true, buttons: 1 }),
                ends: false,
            },
            {
                label: 'a non-primary pointer (a second touch)',
                event: () => pointerMove({ isPrimary: false, buttons: 0 }),
                ends: false,
            },
        ])('once the drag was seen over the page, $label ends it: $ends', ({ event, ends }) => {
            service.start(fileA);
            document.dispatchEvent(new Event('dragover'));

            document.dispatchEvent(event());

            expect(service.isDragging()).toBe(!ends);
            expect(service.draggedItems()).toEqual(ends ? [] : [fileA]);
        });

        it('ignores pointer events before the drag is live, so the gesture that starts it cannot end it', () => {
            service.start(fileA);
            document.dispatchEvent(pointerMove({ isPrimary: true, buttons: 0 }));
            document.dispatchEvent(new Event('mousedown'));

            expect(service.isDragging()).toBe(true);
        });
    });
});
