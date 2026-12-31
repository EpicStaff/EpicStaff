import pytest


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_connect_nonexistent_graph_is_rejected(test_user, make_communicator):
    communicator = make_communicator(999999, test_user)
    connected, code = await communicator.connect()
    assert not connected
    assert code == 4404


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_graph_saved_pushed_via_notifier(test_graph, test_user, make_communicator):
    from asgiref.sync import sync_to_async

    from tables.graph_collab.notifications import GraphEditNotifier

    communicator = make_communicator(test_graph.pk, test_user)
    await communicator.connect()

    # Drain presence_state and user_joined sent on connect.
    await communicator.receive_json_from()
    await communicator.receive_json_from()

    await sync_to_async(GraphEditNotifier.notify_graph_saved)(
        graph_id=test_graph.pk,
        new_save_version=5,
        user=test_user,
        saved_at="2026-01-01T00:00:00",
    )

    msg = await communicator.receive_json_from()
    assert msg["type"] == "graph_saved"
    assert msg["graph_id"] == test_graph.pk
    assert msg["new_save_version"] == 5
    assert msg["saved_by"]["user_id"] == test_user.pk
    assert msg["saved_at"] == "2026-01-01T00:00:00"

    await communicator.disconnect()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_users_connected_to_different_workers_each_see_both_editors(
    test_graph, test_user, second_user, make_worker
):
    comm1 = make_worker()(test_graph.pk, test_user)
    comm2 = make_worker()(test_graph.pk, second_user)

    await comm1.connect()
    msg = await comm1.receive_json_from()
    assert msg["type"] == "presence_state"
    assert [e["user_id"] for e in msg["editors"]] == [test_user.pk]
    await comm1.receive_json_from()  # user_joined (self)

    await comm2.connect()

    msg = await comm1.receive_json_from()
    assert msg["type"] == "user_joined"
    assert msg["editor"]["user_id"] == second_user.pk

    msg = await comm2.receive_json_from()
    assert msg["type"] == "presence_state"
    assert {e["user_id"] for e in msg["editors"]} == {test_user.pk, second_user.pk}

    await comm1.disconnect()
    await comm2.disconnect()
