import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ConversationListToolbarComponent, SEARCH_DEBOUNCE_MS } from './conversation-list-toolbar.component';

describe('ConversationListToolbarComponent', () => {
    let fixture: ComponentFixture<ConversationListToolbarComponent>;
    let searches: string[];

    function type(value: string): void {
        const field = (fixture.nativeElement as HTMLElement).querySelector('input')!;
        field.value = value;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.useFakeTimers();
        fixture = TestBed.createComponent(ConversationListToolbarComponent);
        fixture.componentRef.setInput('isMineOnly', false);
        fixture.componentRef.setInput('canFilterMine', true);
        fixture.detectChanges();
        searches = [];
        fixture.componentInstance.searchChange.subscribe((search) => searches.push(search));
    });

    afterEach(() => vi.useRealTimers());

    it('drops a search still settling when the field is cleared, so it cannot replace the cleared list', () => {
        type('ada');
        type('');
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
        expect(searches).toEqual(['']);
    });
});
