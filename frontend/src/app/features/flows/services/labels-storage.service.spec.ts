import { TestBed } from '@angular/core/testing';
import { LabelDto } from '@shared/models';
import { Subject } from 'rxjs';

import { LabelsApiService } from './labels-api.service';
import { LabelsStorageService } from './labels-storage.service';

describe('LabelsStorageService.loadLabels', () => {
    let response: Subject<LabelDto[]>;
    let getLabels: ReturnType<typeof vi.fn>;
    let storage: LabelsStorageService;

    beforeEach(() => {
        response = new Subject<LabelDto[]>();
        getLabels = vi.fn(() => response);
        TestBed.configureTestingModule({
            providers: [{ provide: LabelsApiService, useValue: { getLabels } }],
        });
        storage = TestBed.inject(LabelsStorageService);
    });

    it('sends one request when two callers load labels at the same time', () => {
        const first: LabelDto[][] = [];
        const second: LabelDto[][] = [];
        storage.loadLabels().subscribe((labels) => first.push(labels));
        storage.loadLabels().subscribe((labels) => second.push(labels));

        const labels = [{ id: 1, name: 'A' } as LabelDto];
        response.next(labels);
        response.complete();

        expect(getLabels).toHaveBeenCalledTimes(1);
        expect(first).toEqual([labels]);
        expect(second).toEqual([labels]);
    });

    it('sends a new request when forced while one is in flight', () => {
        storage.loadLabels().subscribe();
        storage.loadLabels(true).subscribe();

        expect(getLabels).toHaveBeenCalledTimes(2);
    });
});
