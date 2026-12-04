import { TestBed } from '@angular/core/testing';

import { Venv } from '../../models/venv.model';
import { VenvCardComponent } from './venv-card.component';

// jsdom has no ResizeObserver; appOverflowItems only needs it to exist to start measuring.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const VENV: Venv = {
    id: 7,
    name: 'ml base',
    libs: [],
    status: 'completed',
    error: null,
    owner: null,
    created_at: null,
    is_favorite: false,
};

describe('VenvCardComponent opening the venv', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it.each([
        { canEdit: true, opens: 1 },
        { canEdit: false, opens: 0 },
    ])('opens the venv $opens time(s) on a card click, canEdit $canEdit', ({ canEdit, opens }) => {
        TestBed.configureTestingModule({ imports: [VenvCardComponent] });
        const fixture = TestBed.createComponent(VenvCardComponent);
        fixture.componentRef.setInput('venv', VENV);
        fixture.componentRef.setInput('canEdit', canEdit);
        const edits = vi.fn();
        fixture.componentInstance.editRequested.subscribe(edits);
        fixture.detectChanges();

        (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('.venv-card')!.click();

        expect(edits).toHaveBeenCalledTimes(opens);
    });
});
