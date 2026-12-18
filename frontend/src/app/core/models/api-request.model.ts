/** The backend's `max_page_size` for admin lists: the fewest requests for the whole list. */
export const LIST_ALL_PAGE_SIZE = 200;

export interface ApiGetRequest<T> {
    count: number;
    next: string | null;
    previous: string | null;
    results: T[];
}
