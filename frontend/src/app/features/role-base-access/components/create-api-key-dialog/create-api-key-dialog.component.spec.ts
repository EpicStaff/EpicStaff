import { DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CreateApiKeyDialogComponent } from './create-api-key-dialog.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('CreateApiKeyDialogComponent', () => {
    let fixture: ComponentFixture<CreateApiKeyDialogComponent>;
    let httpTesting: HttpTestingController;

    afterEach(() => {
        httpTesting.verify();
        TestBed.inject(ActiveOrgService).clear();
        vi.unstubAllGlobals();
    });

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            imports: [CreateApiKeyDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: DialogRef,
                    useValue: createFakeDialogRef(),
                },
                { provide: ToastService, useValue: { error: vi.fn() } as unknown as ToastService },
            ],
        });
        httpTesting = TestBed.inject(HttpTestingController);
    });

    function render(activeOrgId: number | null): void {
        TestBed.inject(ActiveOrgService).set(activeOrgId);
        fixture = TestBed.createComponent(CreateApiKeyDialogComponent);
        fixture.detectChanges();
    }

    function nameInput(): HTMLInputElement {
        return fixture.nativeElement.querySelector('app-custom-input input');
    }

    function typeName(name: string): void {
        const input = nameInput();
        input.value = name;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function createButton(): HTMLButtonElement {
        const button = Array.from<HTMLElement>(fixture.nativeElement.querySelectorAll('app-button')).find(
            (element) => element.textContent?.trim() === 'Create API key'
        )!;
        return button.querySelector('button')!;
    }

    it('creates the key in the active organization and shows the new key', () => {
        render(7);
        typeName('Deploy Bot');

        createButton().click();

        const request = httpTesting.expectOne('/api/profile/api-keys/');
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toEqual({ name: 'Deploy Bot', expires_in_days: 90, org_id: 7 });

        request.flush({ api_key: 'created-key' });
        fixture.detectChanges();

        expect(fixture.nativeElement.querySelector('app-copy-field .value').textContent.trim()).toBe('created-key');
    });

    it('cannot create a key without an active organization', () => {
        render(null);
        typeName('Deploy Bot');

        expect(createButton().disabled).toBe(true);
    });
});
