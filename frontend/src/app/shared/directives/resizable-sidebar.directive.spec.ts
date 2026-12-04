import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { SidebarCollapseOptions, SidebarWidthOptions, SidebarWidthService } from '../services/sidebar-width.service';
import { ResizableSidebarDirective } from './resizable-sidebar.directive';

const KEY = 'directive-test-sidebar';
const COLLAPSE: SidebarCollapseOptions = { collapsedWidth: 60, collapseThreshold: 120 };
const OPTIONS: SidebarWidthOptions = { minWidth: 180, maxWidth: 320, collapse: COLLAPSE };
const STORAGE_KEY = `sidebar-width:${KEY}`;

@Component({
    imports: [ResizableSidebarDirective],
    template: `
        <div
            #target
            class="target"
        ></div>
        <div
            class="handle"
            [appResizableSidebar]="key"
            [sidebarTarget]="target"
            [sidebarMinWidth]="180"
            [sidebarMaxWidth]="320"
            [sidebarCollapse]="collapse()"
            [sidebarSide]="side()"
        ></div>
    `,
})
class HostComponent {
    readonly key = KEY;
    readonly collapse = signal<SidebarCollapseOptions | null>(COLLAPSE);
    readonly side = signal<'left' | 'right'>('left');
}

describe('ResizableSidebarDirective', () => {
    let fixture: ComponentFixture<HostComponent>;
    let handle: HTMLElement;
    let target: HTMLElement;
    let startWidth: number;
    let frames: FrameRequestCallback[];

    beforeEach(() => {
        localStorage.clear();
        frames = [];
        vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => frames.push(callback));

        // Like the main layout, the owner creates the width (collapsed by default) before the handle renders.
        TestBed.inject(SidebarWidthService).getWidth(KEY, { defaultWidth: 60, ...OPTIONS });
        fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
        const host = fixture.nativeElement as HTMLElement;
        handle = host.querySelector('.handle') as HTMLElement;
        target = host.querySelector('.target') as HTMLElement;

        // jsdom has no layout or pointer capture.
        startWidth = 60;
        target.getBoundingClientRect = () => ({ width: startWidth }) as DOMRect;
        handle.setPointerCapture = vi.fn();
        handle.hasPointerCapture = () => false;
        handle.releasePointerCapture = vi.fn();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    /** Moves the pointer and lets the next animation frame paint it. */
    function moveTo(clientX: number): void {
        document.dispatchEvent(new MouseEvent('pointermove', { clientX, bubbles: true }));
        const pending = frames;
        frames = [];
        pending.forEach((callback) => callback(0));
    }

    function drag(fromX: number, toX: number): void {
        handle.dispatchEvent(new MouseEvent('pointerdown', { clientX: fromX, bubbles: true }));
        moveTo(toX);
    }

    function release(): void {
        document.dispatchEvent(new MouseEvent('pointerup', { bubbles: true }));
    }

    function currentWidth(): number {
        return TestBed.inject(SidebarWidthService).getWidth(KEY)();
    }

    it('snaps across the collapse threshold, persists the width on release and not after a cancelled drag', () => {
        drag(60, 110);
        expect(currentWidth()).toBe(60);

        moveTo(130);
        expect(currentWidth()).toBe(180);

        moveTo(270);
        release();
        expect(currentWidth()).toBe(270);
        expect(localStorage.getItem(STORAGE_KEY)).toBe('270');

        drag(60, 200);
        document.dispatchEvent(new MouseEvent('pointercancel', { bubbles: true }));
        expect(localStorage.getItem(STORAGE_KEY)).toBe('270');
    });
});
