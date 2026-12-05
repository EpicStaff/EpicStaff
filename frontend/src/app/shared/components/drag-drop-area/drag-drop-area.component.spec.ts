import { ComponentFixture, TestBed } from '@angular/core/testing';

import { DragDropAreaComponent } from './drag-drop-area.component';

function dropFile(host: HTMLElement): void {
    const event = new Event('drop', { bubbles: true, cancelable: true });
    const files = { length: 1 } as FileList;
    Object.defineProperty(event, 'dataTransfer', { value: { files, types: ['Files'] } });
    host.querySelector('.drag-drop')!.dispatchEvent(event);
}

describe('DragDropAreaComponent enabled gate', () => {
    let fixture: ComponentFixture<DragDropAreaComponent>;
    let dropped: FileList[];

    function render(enabled: boolean): void {
        fixture = TestBed.createComponent(DragDropAreaComponent);
        fixture.componentRef.setInput('enabled', enabled);
        dropped = [];
        fixture.componentInstance.filesDropped.subscribe((files) => dropped.push(files));
        fixture.detectChanges();
    }

    it('hands dropped files on while enabled', () => {
        render(true);

        dropFile(fixture.nativeElement);

        expect(dropped).toHaveLength(1);
    });

    it('ignores dropped files while disabled', () => {
        render(false);

        dropFile(fixture.nativeElement);

        expect(dropped).toHaveLength(0);
    });
});
