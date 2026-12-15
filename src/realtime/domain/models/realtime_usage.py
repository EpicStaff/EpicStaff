from pydantic import BaseModel, ConfigDict


class RealtimeUsage(BaseModel):
    """Token usage of one provider response, split the way providers price it.

    Each count is disjoint from the others: cached input tokens are not repeated in the
    uncached input counts, so the total input is the sum of the four input fields.
    """

    model_config = ConfigDict(frozen=True)

    text_input_tokens: int = 0
    audio_input_tokens: int = 0
    cached_text_input_tokens: int = 0
    cached_audio_input_tokens: int = 0
    text_output_tokens: int = 0
    audio_output_tokens: int = 0

    @property
    def input_tokens(self) -> int:
        return (
            self.text_input_tokens
            + self.audio_input_tokens
            + self.cached_text_input_tokens
            + self.cached_audio_input_tokens
        )

    @property
    def cached_input_tokens(self) -> int:
        return self.cached_text_input_tokens + self.cached_audio_input_tokens

    @property
    def output_tokens(self) -> int:
        return self.text_output_tokens + self.audio_output_tokens
