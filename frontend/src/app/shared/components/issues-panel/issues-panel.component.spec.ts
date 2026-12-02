import { ComponentFixture, TestBed } from '@angular/core/testing';

import { IssuesPanelComponent } from './issues-panel.component';
import { Issue } from './issues-panel.model';

function render(issues: Issue[]): ComponentFixture<IssuesPanelComponent> {
    const fixture = TestBed.createComponent(IssuesPanelComponent);
    fixture.componentRef.setInput('issues', issues);
    fixture.detectChanges();
    return fixture;
}

function element(fixture: ComponentFixture<IssuesPanelComponent>): HTMLElement {
    return fixture.nativeElement as HTMLElement;
}

function cards(fixture: ComponentFixture<IssuesPanelComponent>): HTMLElement[] {
    return Array.from(element(fixture).querySelectorAll<HTMLElement>('.issues-panel__item'));
}

const WARNING: Issue = {
    id: 'w1',
    type: 'warning',
    title: 'Needs review',
    message: 'The model left the catalog.',
};
const ERROR: Issue = {
    id: 'e1',
    type: 'error',
    title: 'Provider',
    message: 'This field is required.',
    path: 'provider',
};

describe('IssuesPanelComponent', () => {
    it('lists one card per issue with its title and message', () => {
        const fixture = render([WARNING, ERROR]);

        expect(cards(fixture)).toHaveLength(2);
        expect(cards(fixture)[0].textContent).toContain('Needs review');
        expect(cards(fixture)[0].textContent).toContain('The model left the catalog.');
        expect(cards(fixture)[1].textContent).toContain('Provider');
        expect(cards(fixture)[1].textContent).toContain('This field is required.');
    });

    it('marks errors and warnings with their own class so the colour differs', () => {
        const fixture = render([WARNING, ERROR]);

        expect(cards(fixture)[0].classList).toContain('issues-panel__item--warning');
        expect(cards(fixture)[1].classList).toContain('issues-panel__item--error');
    });

    it('shows the issue count in the heading, singular or plural', () => {
        const one = render([ERROR]);
        expect(element(one).querySelector('.issues-panel__heading')!.textContent).toContain('1 issue');

        const two = render([WARNING, ERROR]);
        expect(element(two).querySelector('.issues-panel__heading')!.textContent).toContain('2 issues');
    });

    it('emits the issue when its card is clicked', () => {
        const fixture = render([ERROR]);
        const emitted: Issue[] = [];
        fixture.componentInstance.scrollTo.subscribe((item) => emitted.push(item));

        element(fixture).querySelector<HTMLButtonElement>('.issues-panel__card--interactive')!.click();

        expect(emitted).toEqual([ERROR]);
    });

    it('renders a non-interactive card for an issue with no path', () => {
        const fixture = render([WARNING]);

        expect(element(fixture).querySelector('.issues-panel__card--interactive')).toBeNull();
        expect(element(fixture).querySelector('.issues-panel__card')).not.toBeNull();
    });

    it('emits `closed` when the header X is clicked', () => {
        const fixture = render([ERROR]);
        let closed = 0;
        fixture.componentInstance.closed.subscribe(() => (closed += 1));

        element(fixture).querySelector<HTMLButtonElement>('.issues-panel__header button')!.click();

        expect(closed).toBe(1);
    });
});
