import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { EMPTY } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { LABELS_STORE } from '../../services/labels-store.token';
import { ConfirmationDialogService } from '../cofirm-dialog/confimation-dialog.service';
import { LabelSidebarComponent } from './label-sidebar.component';

// The page slides the sidebar out (SidebarSlideComponent); `open` only tells the header toggle which way it goes.
describe('LabelSidebarComponent open input', () => {
    it.each([
        [true, 'true'],
        [false, 'false'],
    ])('open: %s, its toggle aria-expanded %s', (open, ariaExpanded) => {
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: LABELS_STORE,
                    useValue: {
                        labelTree: signal([]),
                        activeLabelFilter: signal('all'),
                        loadLabels: () => EMPTY,
                        setActiveLabelFilter: () => undefined,
                    },
                },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
            ],
        });
        const fixture = TestBed.createComponent(LabelSidebarComponent);
        fixture.componentRef.setInput('storageKey', 'flows');
        fixture.componentRef.setInput('open', open);
        fixture.detectChanges();
        const host = fixture.nativeElement as HTMLElement;

        expect(
            host.querySelector('.sidebar-header app-sidebar-toggle-button button')!.getAttribute('aria-expanded')
        ).toBe(ariaExpanded);
    });
});
