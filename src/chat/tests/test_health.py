import uuid

from tests.errors import first_error


async def test_http_error_is_not_logged_as_error(client):
    from loguru import logger

    records: list[str] = []
    sink_id = logger.add(records.append, level="ERROR")
    try:
        response = await client.put(f"/chat/public/v1/conversations/{uuid.uuid4()}")
    finally:
        logger.remove(sink_id)
    assert response.status_code == 405 and first_error(response)["code"] == "method_not_allowed"
    assert records == []
