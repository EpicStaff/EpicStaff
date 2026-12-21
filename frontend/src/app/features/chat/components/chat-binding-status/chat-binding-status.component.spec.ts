import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { ChatBinding } from '../../models/chat.model';
import { ChatBindingStatusComponent } from './chat-binding-status.component';

describe('ChatBindingStatusComponent', () => {
    function render(binding: Pick<ChatBinding, 'is_active' | 'broken_reason'>) {
        const fixture = TestBed.createComponent(ChatBindingStatusComponent);
        fixture.componentRef.setInput('binding', binding as ChatBinding);
        fixture.detectChanges();
        const badge = fixture.debugElement.query(By.css('app-status-badge'));
        return {
            label: badge.query(By.css('.status-badge__label')).nativeElement.textContent.trim() as string,
            badge: badge.query(By.css('.status-badge')).nativeElement as HTMLElement,
            host: badge.nativeElement as HTMLElement,
            tooltip: badge.injector.get(MatTooltip),
        };
    }

    it.each([
        ['a live desk', { is_active: true, broken_reason: '' }, 'Live', 'success'],
        ['a paused desk', { is_active: false, broken_reason: '' }, 'Paused', 'neutral'],
        // Broken wins over paused: it is what the operator has to fix first.
        ['a broken paused desk', { is_active: false, broken_reason: 'Flow deleted' }, 'Broken', 'error'],
    ])('shows %s as "%s" in the %s tone', (_case, binding, label, tone) => {
        const shown = render(binding);

        expect(shown.label).toBe(label);
        expect(shown.badge.classList).toContain(`status-badge--${tone}`);
    });

    it('tells why a broken desk is broken, on hover and keyboard focus', () => {
        const shown = render({ is_active: true, broken_reason: 'Flow deleted' });

        expect(shown.tooltip.disabled).toBe(false);
        expect(shown.tooltip.message).toBe('Flow deleted');
        expect(shown.host.getAttribute('tabindex')).toBe('0');
    });

    it('has no tooltip and is not focusable while the desk is not broken', () => {
        const shown = render({ is_active: true, broken_reason: '' });

        expect(shown.tooltip.disabled).toBe(true);
        expect(shown.host.hasAttribute('tabindex')).toBe(false);
    });
});
