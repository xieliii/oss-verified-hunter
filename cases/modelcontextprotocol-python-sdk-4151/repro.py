from collections import deque

import pytest

from mcp.server.mcpserver import AssistantMessage, Context, Message, UserMessage
from mcp.server.mcpserver.prompts.base import Prompt


@pytest.mark.anyio
async def test_prompt_deque_preserves_message_roles_and_order() -> None:
    """The SDK accepts sequences of prompt messages and passes each message through unchanged."""
    question = UserMessage("What color?")
    answer = AssistantMessage("Blue.")

    def conversation() -> deque[Message]:
        return deque([question, answer])

    messages = await Prompt.from_function(conversation).render(None, Context())

    assert isinstance(messages, list)
    assert len(messages) == 2
    assert messages[0] is question
    assert messages[1] is answer


@pytest.mark.anyio
async def test_empty_prompt_deque_renders_no_messages() -> None:
    """An empty sequence should yield no messages, as for the SDK's empty list result."""

    async def conversation() -> deque[Message]:
        return deque()

    assert await Prompt.from_function(conversation).render(None, Context()) == []
