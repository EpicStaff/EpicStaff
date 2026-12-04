import { TestBed } from '@angular/core/testing';

import { DEFAULT_MATCH_SCOPE } from '../../models/audit-filter.models';
import { AuditMatchScopeComponent } from './audit-match-scope.component';

function render() {
    const fixture = TestBed.createComponent(AuditMatchScopeComponent);
    fixture.componentRef.setInput('scope', DEFAULT_MATCH_SCOPE);
    fixture.detectChanges();
    const [, children, rowsBefore, fullHistory] = Array.from(
        (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
    );
    const click = (checkbox: HTMLInputElement) => {
        checkbox.click();
        fixture.detectChanges();
    };
    return { scope: () => fixture.componentInstance.scope(), children, rowsBefore, fullHistory, click };
}

describe('AuditMatchScopeComponent', () => {
    it('drops full history when a narrower scope is unchecked, keeping the other narrower scope', () => {
        const { scope, children, rowsBefore, fullHistory, click } = render();

        click(fullHistory);
        click(children);

        expect(fullHistory.checked).toBe(false);
        expect(children.checked).toBe(false);
        expect(rowsBefore.checked).toBe(true);
        expect(scope()).toMatchObject({ fullSessionHistory: false, children: false, rowsBeforeEnabled: true });
    });
});
