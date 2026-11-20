import { Signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormControl } from '@angular/forms';
import { map } from 'rxjs';

/** The server's rule for a market read token (RFC 6750 `b64token`), checked on the trimmed value. */
const MIN_READ_TOKEN_LENGTH = 16;
const MAX_READ_TOKEN_LENGTH = 1024;
const READ_TOKEN_PATTERN = /^[A-Za-z0-9\-._~+/]+=*$/;

/** What the field says of a token that breaks the rule. Fixed texts: they never repeat what was typed. */
export const READ_TOKEN_PROBLEMS = {
    characters: 'A read token uses only letters, digits and - . _ ~ + /, and may end with =.',
    tooShort: `A read token has at least ${MIN_READ_TOKEN_LENGTH} characters.`,
    tooLong: `A read token has at most ${MAX_READ_TOKEN_LENGTH} characters.`,
} as const;

/** What a read token field holds, without the token: whether anything is typed, and what is wrong with it. */
export interface ReadTokenFieldState {
    filled: boolean;
    problem: string | null;
}

/** Why `value` is not a read token the server accepts; `null` when it is, or when nothing is typed. */
export function readTokenProblem(value: string): string | null {
    const token = value.trim();
    if (token === '') return null;
    if (!READ_TOKEN_PATTERN.test(token)) return READ_TOKEN_PROBLEMS.characters;
    if (token.length < MIN_READ_TOKEN_LENGTH) return READ_TOKEN_PROBLEMS.tooShort;
    if (token.length > MAX_READ_TOKEN_LENGTH) return READ_TOKEN_PROBLEMS.tooLong;
    return null;
}

/**
 * Follows a read token field for the template. The token itself never leaves the form control: the signal holds only
 * whether something is typed and what is wrong with it. Call it in an injection context (a field initializer).
 */
export function watchReadTokenField(control: FormControl<string>): Signal<ReadTokenFieldState> {
    const stateOf = (): ReadTokenFieldState => ({
        filled: control.value.trim() !== '',
        problem: readTokenProblem(control.value),
    });
    return toSignal(control.valueChanges.pipe(map(stateOf)), { initialValue: stateOf() });
}
