import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ToastService } from '../toast.service';
import { ToastComponent } from './toast.component';

describe('ToastComponent', () => {
    it('runs the action of a toast and closes it', () => {
        TestBed.configureTestingModule({
            imports: [ToastComponent],
            providers: [provideHttpClient(), provideHttpClientTesting()],
        });
        const fixture = TestBed.createComponent(ToastComponent);
        const element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        const run = vi.fn();

        TestBed.inject(ToastService).success('Ready.', 15_000, undefined, { action: { label: 'Download', run } });
        fixture.detectChanges();
        element.querySelector<HTMLButtonElement>('.toast-action-btn')!.click();
        fixture.detectChanges();

        expect(run).toHaveBeenCalledOnce();
        expect(element.querySelector('.toast-item')).toBeNull();
    });
});
