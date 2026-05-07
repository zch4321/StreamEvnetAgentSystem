import asyncio
import unittest
from dataclasses import dataclass
from unittest.mock import patch

from infrstructure.event_bus import EventBus
from client.litellm_client import LiteLLMClient
from domain import events
from domain.domain import LLMRequest, Message


@dataclass
class FakeDelta:
	content: str = ""
	reasoning_content: str | None = None


@dataclass
class FakeChoice:
	delta: FakeDelta | None


@dataclass
class FakeFunction:
	name: str
	arguments: str


@dataclass
class FakeToolCall:
	id: str
	function: FakeFunction


@dataclass
class FakeMessage:
	content: str | None
	reasoning_content: str | None = None
	tool_calls: list[FakeToolCall] | None = None


@dataclass
class FakeFinalChoice:
	message: FakeMessage


@dataclass
class FakeChunk:
	id: str
	choices: list[FakeChoice]


@dataclass
class FakeModelResponse:
	choices: list[FakeFinalChoice]
	model: str | None = None


class FakeCustomStreamWrapper:
	def __init__(self, chunks: list[FakeChunk]):
		self._chunks = chunks
		self._iterator = iter(())

	def __aiter__(self):
		self._iterator = iter(self._chunks)
		return self

	async def __anext__(self):
		try:
			return next(self._iterator)
		except StopIteration as exc:
			raise StopAsyncIteration from exc


class LiteLLMClientTests(unittest.IsolatedAsyncioTestCase):
	async def test_generate_publishes_final_response_event_after_stream_finishes(self):
		bus = EventBus()
		queue = asyncio.Queue()
		bus.subscribe(queue)
		client = LiteLLMClient(event_bus=bus, model='test-model')
		request = LLMRequest(messages=[Message(role='user', content='hello')])

		stream = FakeCustomStreamWrapper(
			[
				FakeChunk(id='chunk-1', choices=[FakeChoice(delta=FakeDelta(content='Hel', reasoning_content='think-'))]),
				FakeChunk(id='chunk-2', choices=[FakeChoice(delta=FakeDelta(content='lo', reasoning_content='done'))]),
			]
		)
		final_response = FakeModelResponse(
			choices=[
				FakeFinalChoice(
					message=FakeMessage(
						content='Hello',
						reasoning_content='think-done',
						tool_calls=[FakeToolCall(id='tool-1', function=FakeFunction(name='lookup', arguments='{}'))],
					)
				)
			],
			model='fake-model',
		)

		async def fake_acompletion(**kwargs):
			self.assertEqual(kwargs['model'], 'test-model')
			self.assertTrue(kwargs['stream'])
			self.assertEqual(kwargs['messages'], [{'role': 'user', 'content': 'hello'}])
			return stream

		with patch('client.litellm_client.litellm.acompletion', new=fake_acompletion), \
			 patch('client.litellm_client.litellm.CustomStreamWrapper', new=FakeCustomStreamWrapper), \
			 patch('client.litellm_client.litellm.ModelResponse', new=FakeModelResponse), \
			 patch('client.litellm_client.litellm.stream_chunk_builder', return_value=final_response):
			response = await client.generate(request)

		first_event = queue.get_nowait()
		second_event = queue.get_nowait()
		third_event = queue.get_nowait()
		fourth_event = queue.get_nowait()

		self.assertIsInstance(first_event, events.LLMRequestEvent)
		self.assertIsInstance(second_event, events.LLMChunkEvent)
		self.assertIsInstance(third_event, events.LLMChunkEvent)
		self.assertIsInstance(fourth_event, events.LLMResponseEvent)
		self.assertTrue(queue.empty())

		self.assertIs(fourth_event.llm_request, first_event.llm_request)
		self.assertEqual(second_event.stream_chunks[0].content, 'Hel')
		self.assertEqual(third_event.stream_chunks[0].content, 'lo')
		self.assertEqual(response.content, 'Hello')
		self.assertEqual(response.reasoning_content, 'think-done')
		self.assertEqual(response.model, 'fake-model')
		self.assertEqual(len(response.tool_calls), 1)
		self.assertEqual(response.tool_calls[0].id, 'tool-1')
		self.assertEqual(response.tool_calls[0].function.name, 'lookup')
		self.assertEqual(response.tool_calls[0].function.arguments, '{}')
		self.assertIs(fourth_event.llm_response, response)

	async def test_generate_omits_empty_tool_calls_from_messages(self):
		bus = EventBus()
		client = LiteLLMClient(event_bus=bus, model='test-model')
		request = LLMRequest(messages=[
			Message(role='assistant', content='previous answer', tool_calls=[]),
			Message(role='user', content='follow up'),
		])

		stream = FakeCustomStreamWrapper([
			FakeChunk(id='chunk-1', choices=[FakeChoice(delta=FakeDelta(content='OK'))]),
		])
		final_response = FakeModelResponse(
			choices=[FakeFinalChoice(message=FakeMessage(content='OK', tool_calls=[]))],
			model='fake-model',
		)

		async def fake_acompletion(**kwargs):
			self.assertEqual(kwargs['messages'], [
				{'role': 'assistant', 'content': 'previous answer'},
				{'role': 'user', 'content': 'follow up'},
			])
			return stream

		with patch('client.litellm_client.litellm.acompletion', new=fake_acompletion), \
				 patch('client.litellm_client.litellm.CustomStreamWrapper', new=FakeCustomStreamWrapper), \
				 patch('client.litellm_client.litellm.ModelResponse', new=FakeModelResponse), \
				 patch('client.litellm_client.litellm.stream_chunk_builder', return_value=final_response):
			response = await client.generate(request)

		self.assertEqual(response.content, 'OK')
		self.assertEqual(response.tool_calls, [])


if __name__ == '__main__':
	unittest.main()

