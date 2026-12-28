import { isFocusWithinOrLost } from './focus.util';

describe('isFocusWithinOrLost', () => {
    let container: HTMLElement;
    let insideButton: HTMLButtonElement;
    let otherField: HTMLInputElement;

    beforeEach(() => {
        container = document.createElement('div');
        insideButton = document.createElement('button');
        container.appendChild(insideButton);
        otherField = document.createElement('input');
        document.body.append(container, otherField);
    });

    afterEach(() => {
        container.remove();
        otherField.remove();
    });

    it.each([
        { focus: 'inside the container', focusOn: (): void => insideButton.focus(), expected: true },
        {
            focus: 'lost to the body',
            focusOn: (): void => (document.activeElement as HTMLElement | null)?.blur(),
            expected: true,
        },
        { focus: 'on another field', focusOn: (): void => otherField.focus(), expected: false },
    ])('is $expected with the focus $focus', ({ focusOn, expected }) => {
        focusOn();

        expect(isFocusWithinOrLost(document, container)).toBe(expected);
    });
});
