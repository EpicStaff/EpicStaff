# The model catalog lists more OpenAI transcription models, but these are the ones a
# realtime session's input transcription is known to take; a model OpenAI refuses there
# makes it reject the whole `session.update`, the instructions, tools and voice with it.
OPENAI_REALTIME_TRANSCRIPTION_MODELS: tuple[str, ...] = (
    "whisper-1",
    "gpt-4o-mini-transcribe",
    "gpt-4o-transcribe",
)
