import { TestBed } from '@angular/core/testing';

import { AuditConditionGroup, AuditFilterOp, createAuditConditionGroup } from '../../models/audit-filter.models';
import { AuditConditionFilterComponent } from './audit-condition-filter.component';

// a field matched only as a whole value
const WHOLE_VALUE_OPERATORS: AuditFilterOp[] = ['equals', 'not_equal'];

function render(groups: AuditConditionGroup[], operators: AuditFilterOp[]) {
    const fixture = TestBed.createComponent(AuditConditionFilterComponent);
    fixture.componentRef.setInput('groups', groups);
    fixture.componentRef.setInput('operators', operators);
    fixture.componentRef.setInput('showKey', false);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    const click = (label: string) => {
        const button = Array.from(element.querySelectorAll('button')).find(
            (item) => item.textContent?.trim() === label
        );
        button?.click();
        fixture.detectChanges();
    };
    const ops = () =>
        fixture.componentInstance.groups().map((group) => group.conditions.map((condition) => condition.op));
    return { click, ops };
}

describe('AuditConditionFilterComponent', () => {
    // a condition carrying an operator its field does not offer is sent, and the backend rejects it
    it('starts an added condition and an added group with the first operator of a field offering no contains', () => {
        const { click, ops } = render([createAuditConditionGroup(WHOLE_VALUE_OPERATORS)], WHOLE_VALUE_OPERATORS);

        click('+ Add condition');
        click('+ Add group');

        expect(ops()).toEqual([['equals', 'equals'], ['equals']]);
    });
});
