from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from models.models import ChatMessage, ChatMessageRole
from services.ai.conversational_summary import add_exchange, build_memory_context


class ChatMemoryTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = SimpleNamespace(summary="", messages=[], save=AsyncMock())
        self.summarize = AsyncMock(return_value="Earlier context")

    async def exchange(self, n):
        await add_exchange(self.session, f"q{n}", f"a{n}", summarize=self.summarize)

    def seed(self, count):
        for n in range(count):
            self.session.messages.extend([
                ChatMessage(role=ChatMessageRole.user, content=f"q{n}"),
                ChatMessage(role=ChatMessageRole.assistant, content=f"a{n}"),
            ])

    async def test_two_exchanges_fit_without_summarizing(self):
        self.assertEqual(build_memory_context(self.session), "No previous conversation.")
        await self.exchange(0)
        await self.exchange(1)
        self.summarize.assert_not_awaited()
        self.assertEqual(len(self.session.messages), 4)
        self.assertEqual(self.session.save.await_count, 2)

    async def test_rolls_summary_forward_and_saves_once(self):
        self.seed(2)
        self.session.summary = "Previous"
        await self.exchange(2)
        self.summarize.assert_awaited_once_with(
            "Previous", {"role": "Conversation", "content": "user: q0\nassistant: a0"}
        )
        self.session.save.assert_awaited_once()
        self.assertEqual(
            build_memory_context(self.session),
            "Conversation Summary:\nEarlier context\n\nRecent Conversation:\n"
            "user: q1\nassistant: a1\nuser: q2\nassistant: a2",
        )
        await self.exchange(3)
        self.assertEqual(self.summarize.await_args.args[0], "Earlier context")
        self.assertEqual(len(self.session.messages), 4)

    async def test_legacy_history_is_bounded_before_the_next_write(self):
        self.seed(4)
        context = build_memory_context(self.session)
        self.assertNotIn("q1", context)
        self.assertIn("q2", context)
        self.assertEqual(len(self.session.messages), 8)
        await self.exchange(4)
        self.summarize.assert_awaited_once()
        self.assertEqual(
            self.summarize.await_args.args[1]["content"],
            "user: q0\nassistant: a0\nuser: q1\nassistant: a1\nuser: q2\nassistant: a2",
        )
        self.assertEqual(len(self.session.messages), 4)

    async def test_failure_preserves_history_for_retry_but_bounds_prompt(self):
        self.seed(2)
        self.session.summary = "Previous"
        self.summarize.side_effect = [TimeoutError(), "Recovered"]
        with self.assertLogs("services.ai.conversational_summary", level="WARNING"):
            await self.exchange(2)
        self.assertEqual(self.session.summary, "Previous")
        self.assertEqual(len(self.session.messages), 6)
        self.session.save.assert_awaited_once()
        self.assertNotIn("q0", build_memory_context(self.session))
        await self.exchange(3)
        self.assertIn("q0", self.summarize.await_args.args[1]["content"])
        self.assertEqual(self.session.summary, "Recovered")
        self.assertEqual(len(self.session.messages), 4)

    async def test_blank_summary_does_not_discard_history(self):
        self.seed(2)
        self.summarize.return_value = "  "
        with self.assertLogs("services.ai.conversational_summary", level="WARNING"):
            await self.exchange(2)
        self.assertEqual(len(self.session.messages), 6)
