import pytest

from tables.utils.mixins import SerializedEvent, SSEMixin


class _StreamOfSerializedEvents(SSEMixin):
    def __init__(self, events, **kwargs):
        super().__init__(**kwargs)
        self._events = events

    async def authorize(self, request, *args, **kwargs):
        # Streamed through event_stream() directly: there is no request to authorize.
        return None

    async def get_initial_data(self):
        for event in self._events:
            yield event

    async def get_live_updates(self, pubsub):
        return
        yield  # make this an async generator


async def _frames(events):
    stream = _StreamOfSerializedEvents(events)
    return [frame async for frame in stream._data_generator(stream.get_initial_data)]


@pytest.mark.parametrize(
    "raw_data, expected_data_lines",
    [
        # Sent as published, not encoded again.
        ('{"uuid":"a","text":"Agent ✓"}', 'data: {"uuid":"a","text":"Agent ✓"}\n\n'),
        # Each line gets its own data field.
        ('{\n  "uuid": "a"\n}', 'data: {\ndata:   "uuid": "a"\ndata: }\n\n'),
    ],
)
@pytest.mark.asyncio
async def test_serialized_event_is_framed_without_being_encoded_again(raw_data, expected_data_lines):
    frames = await _frames([SerializedEvent(event="messages", data=raw_data)])

    assert frames == ["event: messages\n", expected_data_lines]
