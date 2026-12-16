"""The usage sample a bulk-delete preview returns is capped, flagged truncated and stable,
and a reference the caller cannot view is never identified.

Dedup, hidden buckets and empty reports are pinned through the delete services
and endpoints; only the over-the-cap sample and the per-item visibility are pinned here.
"""

from tables.services.delete_services.usage import BucketCollector


def test_sample_over_the_cap_is_the_lowest_ids_in_order_and_marked_truncated():
    collector = BucketCollector("flows", visible=set)
    # Source queries have no ORDER BY: rows arrive in any order.
    collector.add_rows((1, ref_id, f"flow {ref_id}") for ref_id in [9, 3, 7, 1, 5, 2])

    bucket = collector.bucket_for(1)

    assert bucket.visible_count == 6
    assert [ref.id for ref in bucket.visible_sample] == [1, 2, 3, 5, 7]
    assert bucket.truncated is True


def test_a_ref_the_caller_cannot_view_is_named_without_its_id_and_blocks():
    collector = BucketCollector("flows", visible=lambda ref_ids: {11})
    collector.add(1, 10, "Payroll")
    collector.add(1, 11, "Order status")

    bucket = collector.bucket_for(1)

    assert [(ref.id, ref.name) for ref in bucket.visible_sample] == [(None, "Payroll"), (11, "Order status")]
    assert bucket.has_hidden is True
