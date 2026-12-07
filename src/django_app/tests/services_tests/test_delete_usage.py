"""The usage sample a bulk-delete preview returns is capped, flagged truncated and stable.

Dedup, hidden buckets and empty reports are pinned through the delete services
and endpoints; only the over-the-cap sample is pinned here.
"""

from tables.services.delete_services.usage import BucketCollector


def test_sample_over_the_cap_is_the_lowest_ids_in_order_and_marked_truncated():
    collector = BucketCollector("flows", visible=True)
    # Source queries have no ORDER BY: rows arrive in any order.
    collector.add_rows((1, ref_id, f"flow {ref_id}") for ref_id in [9, 3, 7, 1, 5, 2])

    bucket = collector.bucket_for(1)

    assert bucket.visible_count == 6
    assert [ref.id for ref in bucket.visible_sample] == [1, 2, 3, 5, 7]
    assert bucket.truncated is True
