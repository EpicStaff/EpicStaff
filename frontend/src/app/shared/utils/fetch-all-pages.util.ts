import { defer, EMPTY, expand, map, Observable, reduce, tap } from 'rxjs';

/** The most a limit/offset list endpoint hands out per request (the backend's `max_limit`). */
export const FETCH_ALL_PAGES_LIMIT = 100;

/** The part of a limit/offset page this helper reads. */
export interface CountedPage<Item> {
    count: number;
    results: Item[];
}

/**
 * Every item of a limit/offset paged list, in order: asks for the first page, then the next offset
 * until it has `count` items. Meant for lists that usually fit in one page, so usually one request. An empty
 * page ends it early, so a shrinking list can't loop forever.
 *
 * A row added or deleted between two page requests shifts the rows after it, so one of them can be missing or
 * repeated until the list is loaded again.
 */
export function fetchAllPages<Item>(
    fetchPage: (limit: number, offset: number) => Observable<CountedPage<Item>>,
    limit: number = FETCH_ALL_PAGES_LIMIT
): Observable<Item[]> {
    const fetchFrom = (offset: number): Observable<{ page: CountedPage<Item>; offset: number }> =>
        fetchPage(limit, offset).pipe(map((page) => ({ page, offset })));
    return fetchFrom(0).pipe(
        expand(({ page, offset }) => {
            const nextOffset = offset + page.results.length;
            return page.results.length > 0 && nextOffset < page.count ? fetchFrom(nextOffset) : EMPTY;
        }),
        reduce((items: Item[], { page }) => items.concat(page.results), [])
    );
}

/**
 * `fetchAllPages` for an endpoint that sends its rows inside an object with other fields. Emits that object once,
 * as the last page had it, with every row in it: `toPage` reads one response's rows and total, `withItems` puts
 * all the rows back.
 */
export function fetchAllPagesWithin<ListResponse, Item>(
    fetchResponse: (limit: number, offset: number) => Observable<ListResponse>,
    toPage: (response: ListResponse) => CountedPage<Item>,
    withItems: (response: ListResponse, items: Item[]) => ListResponse,
    limit: number = FETCH_ALL_PAGES_LIMIT
): Observable<ListResponse> {
    return defer(() => {
        let lastResponse: ListResponse;
        return fetchAllPages(
            (pageLimit, offset) =>
                fetchResponse(pageLimit, offset).pipe(
                    tap((response) => (lastResponse = response)),
                    map(toPage)
                ),
            limit
        ).pipe(map((items) => withItems(lastResponse, items)));
    });
}
