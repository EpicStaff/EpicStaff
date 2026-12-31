"""
Presence is counted per user across every Django worker: a second tab of a present user
announces nothing, closing one of two tabs keeps the user present silently, closing the last
tab announces user_left once and drops the user. The two tabs are open on different workers.
"""

import pytest


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_second_tab_does_not_broadcast_duplicate_user_joined(
    test_graph, test_user, second_user, make_worker
):
    first_worker, second_worker = make_worker(), make_worker()
    observer = first_worker(test_graph.pk, second_user)
    tab1 = first_worker(test_graph.pk, test_user)
    tab2 = second_worker(test_graph.pk, test_user)

    await observer.connect()
    await observer.receive_json_from()  # presence_state
    await observer.receive_json_from()  # user_joined (self)

    await tab1.connect()
    msg = await observer.receive_json_from()
    assert msg["type"] == "user_joined"
    assert msg["editor"]["user_id"] == test_user.pk
    await tab1.receive_json_from()  # presence_state to tab1

    await tab2.connect()
    msg = await tab2.receive_json_from()
    assert msg["type"] == "presence_state"

    assert await observer.receive_nothing()

    await tab1.disconnect()
    await tab2.disconnect()
    await observer.disconnect()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_user_left_is_broadcast_only_when_the_last_tab_closes(
    test_graph, test_user, second_user, make_worker
):
    first_worker, second_worker = make_worker(), make_worker()

    async def editors_shown_to_a_newcomer():
        newcomer = first_worker(test_graph.pk, second_user)
        await newcomer.connect()
        presence_state = await newcomer.receive_json_from()
        await newcomer.disconnect()
        return sorted(editor["user_id"] for editor in presence_state["editors"])

    observer = first_worker(test_graph.pk, second_user)
    tab1 = first_worker(test_graph.pk, test_user)
    tab2 = second_worker(test_graph.pk, test_user)

    await observer.connect()
    await observer.receive_json_from()  # presence_state
    await observer.receive_json_from()  # user_joined (self)

    await tab1.connect()
    await observer.receive_json_from()  # user_joined for test_user
    await tab1.receive_json_from()  # presence_state

    await tab2.connect()
    await tab2.receive_json_from()  # presence_state

    await tab1.disconnect()
    assert await observer.receive_nothing()
    assert await editors_shown_to_a_newcomer() == sorted([second_user.pk, test_user.pk])

    await tab2.disconnect()
    msg = await observer.receive_json_from()
    assert msg["type"] == "user_left"
    assert msg["user_id"] == test_user.pk
    assert await observer.receive_nothing()
    assert await editors_shown_to_a_newcomer() == [second_user.pk]

    await observer.disconnect()
