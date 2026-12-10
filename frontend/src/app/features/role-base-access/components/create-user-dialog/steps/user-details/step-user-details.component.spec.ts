import { ComponentFixture, TestBed } from '@angular/core/testing';

import { StepUserDetailsComponent } from './step-user-details.component';

describe('StepUserDetailsComponent', () => {
    let fixture: ComponentFixture<StepUserDetailsComponent>;
    let element: HTMLElement;

    function render(editMode: boolean): void {
        fixture = TestBed.createComponent(StepUserDetailsComponent);
        fixture.componentRef.setInput('editMode', editMode);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    it('marks the email and password as a new account so the browser does not autofill the admin credentials', () => {
        render(false);

        const email = element.querySelector<HTMLInputElement>('input#user-details-email')!;
        const password = element.querySelector<HTMLInputElement>('input#user-details-password')!;

        expect(email.getAttribute('autocomplete')).toBe('off');
        expect(password.getAttribute('autocomplete')).toBe('new-password');
    });
});
