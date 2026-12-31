def code_result_channel(base_channel: str, recipient: str) -> str:
    """Name of the pub/sub channel the sandbox publishes one service's code results to.

    Each producer names itself in ``ExecutionRequest.reply_to`` and reads only its own
    channel, so no service parses results meant for another. Producers and sandbox both
    pass their shared ``CODE_RESULT_CHANNEL`` setting as ``base_channel``; the sandbox
    never takes a channel name from the request payload, only a recipient it validated.
    """
    return f"{base_channel}:{recipient}"
