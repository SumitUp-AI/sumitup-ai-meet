import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from models.models import (
    User,
    ChatMessage,
    ChatMessageSession,
    ChatMessageRole,
)


logger = logging.getLogger(__name__)
RECENT_MESSAGE_LIMIT = 4


async def get_or_create_chat_session(
    current_user: User,
) -> ChatMessageSession:

    session = await ChatMessageSession.find_one(
        ChatMessageSession.user.id == current_user.id
    )
    if session:
        return session

    session = ChatMessageSession(
        user=current_user,
        summary="",
        messages=[],
        updated_at=datetime.now(timezone.utc),
    )
    
    await session.insert()

    return session

def _format_messages(messages: list[ChatMessage]) -> str:
    return "\n".join(f"{message.role.value}: {message.content}" for message in messages)


def build_memory_context(
    session: ChatMessageSession,
) -> str:

    parts = []

    if session.summary:
        parts.append(
            f"Conversation Summary:\n{session.summary}"
        )

    if session.messages:
        # Bound retrieval even for legacy sessions or a failed summary attempt.
        recent_conversation = _format_messages(session.messages[-RECENT_MESSAGE_LIMIT:])

        parts.append(
            f"Recent Conversation:\n{recent_conversation}"
        )

    if not parts:
        return "No previous conversation."

    return "\n\n".join(parts)

async def add_exchange(
    session: ChatMessageSession,
    user_message: str,
    assistant_message: str,
    *,
    summarize: Callable[[str, dict[str, str]], Awaitable[str]],
):
    session.messages.append(
        ChatMessage(
            role=ChatMessageRole.user,
            content=user_message,
        )
    )

    session.messages.append(
        ChatMessage(
            role=ChatMessageRole.assistant,
            content=assistant_message,
        )
    )

    overflow = session.messages[:-RECENT_MESSAGE_LIMIT]
    if overflow:
        # Merge the backlog in one call, including any previously deferred turns.
        history = {"role": "Conversation", "content": _format_messages(overflow)}
        try:
            summary = await summarize(session.summary or "", history)
        except Exception:
            # Do not log conversation data or drop an otherwise valid answer.
            summary = None

        if summary and summary.strip():
            session.summary = summary.strip()
            session.messages = session.messages[-RECENT_MESSAGE_LIMIT:]
        else:
            logger.warning("Chat summary unavailable, retaining messages for retry")

    session.updated_at = datetime.now(timezone.utc)
    await session.save()
