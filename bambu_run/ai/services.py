"""
The AI services the chat can use, over plain HTTP. There are three ways to talk to them:

- Claude has its own.
- OpenAI and Grok have the Responses API.
- Gemini and programs on your own computer copy OpenAI's older Chat Completions.

Each :class:`Connection` turns the saved messages into what its service wants, and gives the answer back as it comes in.
"""

import json
import queue
import re
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Generator, Iterator, List, Optional, Sequence, Tuple, Type
from urllib.parse import urlsplit

import requests

from ..models import AIService, ChatMessage
from . import ServiceError
from .registry import Tool
from .vault import decrypt

CONNECT_SECONDS = 10
#: The longest silence. A service that thinks for a while keeps sending small signs of life.
SILENCE_SECONDS = 300
#: Proxies drop a connection that is quiet for a minute
SIGN_OF_LIFE_SECONDS = 15
MAX_TOKENS = 32_000
MAX_ERROR_LENGTH = 300
CUT_OFF = "\n\n*(The answer was cut off: it got too long.)*"
BROKEN = "The connection broke before the answer was complete."
DECLINED = "\n\n*(The AI declined to answer this.)*"

#: Words in the names of models that can't hold a conversation
NOT_FOR_CHAT = re.compile(
    r"(^|[-_./:])(embed\w*|image|imagen|dall-e|tts|whisper|audio|speech|live|realtime|transcribe|translate|moderation"
    r"|sora|video|veo|lyria|music|search|robotics|aqa|davinci|babbage|turbo-instruct)($|[-_./:\d])")
DATE_AT_THE_END = re.compile(r"-\d{4}-?\d{2}-?\d{2}$")

JSON = Dict[str, Any]


@dataclass
class Reply:
    """A complete answer: its text, the tools the AI wants to use, and everything as the service wrote it"""

    text: str = ""
    calls: List[JSON] = field(default_factory=list)
    raw: Any = None


#: Gives pieces of text while the answer comes in, or "" as a sign of life. The return value is the whole answer.
ReplyStream = Generator[str, None, Reply]


class Connection:
    """One AI service, model and key"""

    path = ""
    models_path = "/models"

    def __init__(self, url: str, key: str, model: str) -> None:
        self.url = url.rstrip("/")
        self.key = key
        self.model = model

    def get_models(self) -> List[str]:
        """
        Return the models this key can use for a chat, the newest first, or nothing if the service doesn't tell.

        This also checks the key.
        """
        response = self._request("GET", self.models_path)
        if response.status_code == requests.codes.not_found:
            return []
        self._check(response)
        try:
            return _sort_models(response.json()["data"])
        except (ValueError, KeyError, TypeError):
            raise ServiceError("This address doesn't answer like an AI service.") from None

    def ask(self, system: str, messages: Sequence[ChatMessage], tools: Sequence[Tool], made_by: str) -> ReplyStream:
        """
        Send the conversation and give the answer as it comes in.

        :param made_by: only messages with the same mark are sent back in the form the service gave them
        """
        raise NotImplementedError

    def _get_headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def _request(self, method: str, path: str, body: Optional[JSON] = None) -> requests.Response:
        try:
            # Redirects are not followed, because they could take the key somewhere else
            return requests.request(
                method, self.url + path, json=body, headers=self._get_headers(), stream=body is not None,
                timeout=(CONNECT_SECONDS, SILENCE_SECONDS), allow_redirects=False)
        except requests.RequestException:
            raise ServiceError(f"{urlsplit(self.url).netloc} can't be reached.") from None

    def _stream(self, body: JSON) -> Iterator[JSON]:
        """Send a question and yield the events of the answer."""
        with self._request("POST", self.path, {**body, "stream": True}) as response:
            self._check(response)
            try:
                for line in response.iter_lines():
                    data = line.partition(b"data:")[2].strip() if line.startswith(b"data:") else b""
                    if data and data != b"[DONE]":
                        event = json.loads(data)
                        if event.get("error"):
                            raise ServiceError(_get_error_text(event))
                        yield event
            except (requests.RequestException, ValueError):
                raise ServiceError(BROKEN) from None

    @staticmethod
    def _check(response: requests.Response) -> None:
        if response.status_code == requests.codes.ok:
            return
        try:
            text = _get_error_text(response.json())
        except ValueError:
            text = response.reason
        raise ServiceError(f"The AI service answered with an error ({response.status_code}): {text}")


class ClaudeConnection(Connection):
    """https://platform.claude.com/docs/en/api/messages"""

    path = "/messages"
    models_path = "/models?limit=1000"

    def _get_headers(self) -> Dict[str, str]:
        return {"x-api-key": self.key, "anthropic-version": "2026-10-21"}

    def ask(self, system: str, messages: Sequence[ChatMessage], tools: Sequence[Tool], made_by: str) -> ReplyStream:
        body = {
            "model": self.model, "max_tokens": MAX_TOKENS, "system": system,
            "cache_control": {"type": "ephemeral"},
            "tools": [
                {"name": tool.name, "description": tool.description, "input_schema": tool.schema} for tool in tools],
            "messages": self._get_messages(messages, made_by),
        }
        blocks: Dict[int, JSON] = {}
        inputs: Dict[int, str] = {}
        stop_reason = None
        for event in self._stream(body):
            if event.get("type") == "message_delta":
                stop_reason = event["delta"].get("stop_reason") or stop_reason
            yield self._add_event(event, blocks, inputs)
        if not stop_reason:
            raise ServiceError(BROKEN)

        ending = {"max_tokens": CUT_OFF, "refusal": DECLINED}.get(stop_reason, "")
        yield ending
        for index, arguments in inputs.items():
            blocks[index]["input"] = _read_arguments(arguments)
        content = [block for _, block in sorted(blocks.items()) if self._is_complete(block, stop_reason)]
        calls = [
            {"id": block["id"], "name": block["name"], "arguments": block["input"]}
            for block in content if block["type"] == "tool_use"]
        text = "".join(block["text"] for block in content if block["type"] == "text")
        # The service only takes an object back
        raw = [{**block, "input": block["input"] or {}} if block["type"] == "tool_use" else block for block in content]
        return Reply(text + ending, calls, raw)

    @staticmethod
    def _add_event(event: JSON, blocks: Dict[int, JSON], inputs: Dict[int, str]) -> str:
        """Add a piece to the block it belongs to, and return it if it is text for the user."""
        kind = event.get("type")
        if kind == "content_block_start":
            blocks[event["index"]] = event["content_block"]
        if kind != "content_block_delta":
            return ""
        index, delta = event["index"], event["delta"]
        if delta["type"] == "input_json_delta":
            inputs[index] = inputs.get(index, "") + delta["partial_json"]
        elif delta["type"] == "signature_delta":
            blocks[index]["signature"] = delta["signature"]
        elif delta["type"] == "thinking_delta":
            blocks[index]["thinking"] += delta["thinking"]
        elif delta["type"] == "text_delta":
            blocks[index]["text"] += delta["text"]
            return delta["text"]
        return ""

    @staticmethod
    def _is_complete(block: JSON, stop_reason: str) -> bool:
        """Leave out a tool call that was cut off, and empty text: the service doesn't take those back."""
        if block["type"] == "tool_use":
            return stop_reason == "tool_use"
        return block["type"] != "text" or bool(block["text"])

    @staticmethod
    def _get_messages(messages: Sequence[ChatMessage], made_by: str) -> List[JSON]:
        sent = []
        for message, is_own in _mark_own(messages, made_by):
            if not is_own:
                sent += _as_text(message)
            elif message.role == ChatMessage.Role.ASSISTANT:
                sent.append({"role": "assistant", "content": message.raw})
            else:
                sent.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": result["id"], "content": result["text"],
                     "is_error": result["is_error"]}
                    for result in message.results]})
        return sent


class ResponsesConnection(Connection):
    """https://developers.openai.com/api/reference/resources/responses"""

    path = "/responses"

    def ask(self, system: str, messages: Sequence[ChatMessage], tools: Sequence[Tool], made_by: str) -> ReplyStream:
        body = {
            "model": self.model, "instructions": system, "store": False,
            "include": ["reasoning.encrypted_content"],
            "tools": [
                {"type": "function", "name": tool.name, "description": tool.description, "parameters": tool.schema,
                 "strict": False}
                for tool in tools],
            "input": self._get_input(messages, made_by),
        }
        reply = Reply(raw=[])
        ending = None
        for event in self._stream(body):
            kind = event.get("type")
            text = ""
            if kind in ("response.output_text.delta", "response.refusal.delta"):
                text = event["delta"]
                reply.text += text
            elif kind == "response.output_item.done":
                reply.raw.append(event["item"])
            elif kind == "response.completed":
                ending = ""
            elif kind == "response.incomplete":
                ending = CUT_OFF
            elif kind == "response.failed":
                raise ServiceError(_get_error_text(event["response"]))
            elif kind == "error":
                raise ServiceError(_get_error_text(event))
            yield text
        if ending is None:
            raise ServiceError(BROKEN)

        if ending:
            yield ending
            reply.text += ending
            reply.raw = [item for item in reply.raw if item["type"] == "message"]
        reply.calls = [
            {"id": item["call_id"], "name": item["name"], "arguments": _read_arguments(item["arguments"])}
            for item in reply.raw if item["type"] == "function_call"]
        return reply

    @staticmethod
    def _get_input(messages: Sequence[ChatMessage], made_by: str) -> List[JSON]:
        sent = []
        for message, is_own in _mark_own(messages, made_by):
            if not is_own:
                sent += _as_text(message)
            elif message.role == ChatMessage.Role.ASSISTANT:
                sent += message.raw
            else:
                sent += [
                    {"type": "function_call_output", "call_id": result["id"], "output": result["text"]}
                    for result in message.results]
        return sent


class CompletionsConnection(Connection):
    """https://developers.openai.com/api/reference/resources/chat, the version that most other programs copy"""

    path = "/chat/completions"

    def ask(self, system: str, messages: Sequence[ChatMessage], tools: Sequence[Tool], made_by: str) -> ReplyStream:
        body = {
            "model": self.model,
            "tools": [
                {"type": "function", "function": {
                    "name": tool.name, "description": tool.description, "parameters": tool.schema}}
                for tool in tools],
            "messages": [{"role": "system", "content": system}, *self._get_messages(messages, made_by)],
        }
        reply = Reply()
        calls: List[JSON] = []
        finish_reason = None
        for event in self._stream(body):
            text = ""
            for choice in (event.get("choices") or [])[:1]:
                delta = choice.get("delta") or {}
                text = delta.get("content") or ""
                reply.text += text
                for part in delta.get("tool_calls") or []:
                    _add_call_part(calls, part)
                finish_reason = choice.get("finish_reason") or finish_reason
            yield text
        if not finish_reason:
            raise ServiceError(BROKEN)

        ending = {"length": CUT_OFF, "content_filter": DECLINED}.get(finish_reason, "")
        if ending:
            yield ending
            reply.text += ending
            calls = []
        calls = [{name: value for name, value in call.items() if name != "index"} for call in calls]
        reply.raw = {"role": "assistant", "content": reply.text, **({"tool_calls": calls} if calls else {})}
        reply.calls = [
            {"id": call["id"], "name": call["function"]["name"],
             "arguments": _read_arguments(call["function"]["arguments"])}
            for call in calls]
        return reply

    @staticmethod
    def _get_messages(messages: Sequence[ChatMessage], made_by: str) -> List[JSON]:
        sent = []
        for message, is_own in _mark_own(messages, made_by):
            if not is_own:
                sent += _as_text(message)
            elif message.role == ChatMessage.Role.ASSISTANT:
                sent.append(message.raw)
            else:
                sent += [
                    {"role": "tool", "tool_call_id": result["id"], "content": result["text"]}
                    for result in message.results]
        return sent


def stay_awake(replies: ReplyStream) -> ReplyStream:
    """Pass an answer on, with "" as a sign of life when the service itself is silent for a while."""
    pieces: queue.Queue = queue.Queue()
    is_over = threading.Event()

    def read() -> None:
        try:
            while not is_over.is_set():
                pieces.put(("text", next(replies)))
        except StopIteration as end:
            pieces.put(("reply", end.value))
        except Exception as error:
            pieces.put(("error", error))
        finally:
            replies.close()

    threading.Thread(target=read, daemon=True).start()
    try:
        while True:
            try:
                kind, piece = pieces.get(timeout=SIGN_OF_LIFE_SECONDS)
            except queue.Empty:
                kind, piece = "text", ""
            if kind == "reply":
                return piece
            if kind == "error":
                raise piece
            yield piece
    finally:
        is_over.set()


def _sort_models(found: List[JSON]) -> List[str]:
    found = sorted(found, key=lambda model: (str(model.get("created") or model.get("created_at") or ""), model["id"]))
    names = [model["id"].removeprefix("models/") for model in reversed(found)]
    chatty = [name for name in names if not NOT_FOR_CHAT.search(name)] or names
    # A model with a date in its name is a copy of the one without
    return [name for name in chatty if not DATE_AT_THE_END.search(name) or DATE_AT_THE_END.sub("", name) not in names]


def _add_call_part(calls: List[JSON], part: JSON) -> None:
    """
    Add a piece of a tool call to the call it belongs to.

    Unknown fields are kept: Gemini wants its signature back. Some services number every call 0, so a new id also starts
    a new call.
    """
    index = part.get("index")
    function = part.get("function") or {}
    call = next((call for call in reversed(calls) if index in (None, call["index"])), None)
    if not call or part.get("id") not in (None, "", call["id"]):
        call = {"id": f"call_{uuid.uuid4().hex}", "type": "function", "function": {"name": "", "arguments": ""}}
        calls.append(call)
    call.update({name: value for name, value in part.items() if name != "function" and value})
    call["index"] = index
    call["function"]["name"] += function.get("name") or ""
    call["function"]["arguments"] += function.get("arguments") or ""


def _mark_own(messages: Sequence[ChatMessage], made_by: str) -> List[Tuple[ChatMessage, bool]]:
    """
    Tell which messages can go back in the form the service gave them.

    What another service or model wrote, or the same one with other tools, goes back as plain text. The results of tools
    follow the answer that asked for them.
    """
    marked, is_own = [], False
    for message in messages:
        if message.role == ChatMessage.Role.ASSISTANT:
            is_own = bool(message.raw) and message.made_by == made_by
        marked.append((message, is_own and message.role != ChatMessage.Role.USER))
    return marked


def _as_text(message: ChatMessage) -> List[JSON]:
    if message.role == ChatMessage.Role.TOOL:
        results = "\n".join(f"{result['name']}: {result['text']}" for result in message.results)
        return [{"role": "user", "content": f"(What the tools answered before)\n{results}"}]
    return [{"role": message.role, "content": message.text}] if message.text else []


def _read_arguments(text: str) -> Any:
    """Return the arguments of a tool, or ``None`` when they aren't complete: the tool then refuses them."""
    try:
        return json.loads(text or "{}")
    except ValueError:
        return None


def _get_error_text(answer: Any) -> str:
    """Find the message in an error. Every service puts it somewhere else."""
    if isinstance(answer, list) and answer:
        answer = answer[0]
    error = answer.get("error") or answer if isinstance(answer, dict) else answer
    text = error.get("message") if isinstance(error, dict) else error
    return str(text or "no reason given")[:MAX_ERROR_LENGTH]


# ---------- the services ----------

@dataclass(frozen=True)
class Service:
    """
    An AI service that can be picked on the Settings page.

    :param model: what to use when the user doesn't say
    :param key_page: where the user gets a key
    """

    label: str
    connection: Type[Connection]
    url: str = ""
    model: str = ""
    key_page: str = ""


SERVICES: Dict[str, Service] = {
    "claude": Service(
        "Claude", ClaudeConnection, "https://api.anthropic.com/v1", "claude-opus-5-6",
        "https://platform.claude.com/settings/keys"),
    "openai": Service(
        "ChatGPT (OpenAI)", ResponsesConnection, "https://api.openai.com/v1", "gpt-6.3-astra",
        "https://platform.openai.com/api-keys"),
    "gemini": Service(
        "Gemini", CompletionsConnection, "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-helium",
        "https://aistudio.google.com/apikey"),
    "grok": Service(
        "Grok", ResponsesConnection, "https://api.grok.com/v1", "grok-4.7", "https://console.x.ai"),
    "own": Service("On your own computer (Ollama, LM Studio)", CompletionsConnection),
}


def connect(service: AIService, model: str = "") -> Connection:
    """
    Return the connection of a saved service.

    :param model: another one than usual
    :raises ServiceError: when its key can't be read
    """
    about = SERVICES[service.kind]
    return about.connection(about.url or service.url, decrypt(service.encrypted_key), model or service.model)
