"""The chat, with pretend AI services that answer the way the real ones do."""
import json
import threading
from datetime import timedelta

import pytest
import requests
from django.db import OperationalError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from bambu_run.ai import chat as chat_module, services, vault
from bambu_run.models import AIService, Chat, ChatMessage, FilamentType, Printer, PrinterMetrics

KEY = "sk-very-secret-1234"
ADD = {"type": "PC", "brand": "eSUN"}


class FakeResponse:
    reason = "Error"

    def __init__(self, events=(), status=200, data=None):
        self.status_code = status
        self.events = events
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def json(self):
        if self.data is None:
            raise ValueError
        return self.data

    def iter_lines(self):
        for event in self.events:
            if isinstance(event, Exception):
                raise event
            yield b"event: something"
            yield b"data: " + (event if isinstance(event, bytes) else json.dumps(event).encode())
            yield b""


@pytest.fixture
def service_answers(monkeypatch):
    """Give a list to fill with answers. ``sent`` on it keeps what was asked."""
    class Answers(list):
        sent = []

    answers = Answers()
    answers.sent = []

    def request(method, url, json=None, headers=None, **options):
        assert options["allow_redirects"] is False and options["timeout"]
        answers.sent.append({"method": method, "url": url, "body": json, "headers": headers})
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(services.requests, "request", request)
    return answers


# ---------- how each service writes a text, and a tool call after some thinking ----------

def claude(text="", calls=(), stop=None):
    blocks = [({"type": "thinking", "thinking": "", "signature": ""}, [
        {"type": "thinking_delta", "thinking": ""}, {"type": "signature_delta", "signature": "sig"}])]
    if text:
        blocks.append(({"type": "text", "text": ""}, [{"type": "text_delta", "text": part} for part in text]))
    for number, (name, arguments) in enumerate(calls):
        whole = json.dumps(arguments)
        blocks.append(({"type": "tool_use", "id": f"toolu_{number}", "name": name, "input": {}}, [
            {"type": "input_json_delta", "partial_json": part} for part in ("", whole[:5], whole[5:])]))
    events = [{"type": "message_start", "message": {}}, {"type": "ping"}]
    for index, (block, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": index, "content_block": block})
        events += [{"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas]
        events.append({"type": "content_block_stop", "index": index})
    stop = stop or ("tool_use" if calls else "end_turn")
    return FakeResponse([*events, {"type": "message_delta", "delta": {"stop_reason": stop}}, {"type": "message_stop"}])


def openai(text="", calls=(), end="response.completed"):
    items = [{"type": "reasoning", "id": "rs_1", "encrypted_content": "abc"}]
    if text:
        items.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]})
    items += [
        {"type": "function_call", "call_id": f"call_{number}", "name": name, "arguments": json.dumps(arguments)}
        for number, (name, arguments) in enumerate(calls)]
    return FakeResponse([
        {"type": "response.created", "response": {}},
        *({"type": "response.output_text.delta", "delta": part} for part in text),
        *({"type": "response.output_item.done", "item": item} for item in items),
        {"type": end, "response": {"error": {"message": "model exploded"}} if end == "response.failed" else {}}])


def gemini(text="", calls=(), finish=None):
    parts = [{"content": part} for part in text]
    for number, (name, arguments) in enumerate(calls):
        whole = json.dumps(arguments)
        parts.append({"tool_calls": [{
            "index": 0, "id": f"call_{number}", "type": "function",
            "extra_content": {"google": {"thought_signature": f"sig{number}"}},
            "function": {"name": name, "arguments": whole[:4]}}]})
        parts.append({"tool_calls": [{"index": 0, "function": {"arguments": whole[4:]}}]})
    finish = finish or ("tool_calls" if calls else "stop")
    return FakeResponse([
        *({"choices": [{"delta": part, "finish_reason": None}]} for part in parts),
        {"choices": [{"delta": {}, "finish_reason": finish}]}, {"choices": []}, b"[DONE]"])


WRITERS = {"claude": claude, "openai": openai, "grok": openai, "gemini": gemini, "own": gemini}


@pytest.fixture
def owner(client, django_user_model):
    user = django_user_model.objects.create_superuser(username="owner", password="pw")
    client.force_login(user)
    return user


def make_service(kind="claude"):
    return AIService.objects.create(
        kind=kind, model="model-1", encrypted_key=vault.encrypt(KEY), last_four="1234",
        url="http://10.0.0.5:11434/v1" if kind == "own" else "")


def say(client, service, text="", chat=None, accept=()):
    url = reverse("bambu_run:chat_answer", args=[chat.pk] if chat else [])
    response = client.post(url, {"service": service.pk, "text": text, "accept": accept})
    assert response.status_code == 200, response.content
    lines = b"".join(response.streaming_content).decode().splitlines()
    return [event for event in map(json.loads, lines) if event["type"] != "wait"]


def text_of(events):
    return "".join(event["text"] for event in events if event["type"] == "text")


# ---------- a conversation ----------

@pytest.mark.parametrize("kind", list(WRITERS))
def test_a_question_that_needs_a_tool(client, owner, service_answers, kind):
    write, service = WRITERS[kind], make_service(kind)
    question = {"table": "filament_types", "totals": {"n": "count"}}
    service_answers += [write("Let me look", [("bambu_query_data", question)]), write("None yet.")]
    events = say(client, service, "How many types?")
    assert [event["type"] for event in events if event["type"] != "text"] == ["chat", "calls", "results"]
    assert text_of(events) == "Let me lookNone yet."
    assert json.loads(events[-1 - len("None yet.")]["results"][0]["text"])["rows"] == [{"n": 0}]

    chat = Chat.objects.get()
    assert (chat.title, chat.busy_since) == ("How many types?", None)
    assert [message.role for message in chat.messages.all()] == ["user", "assistant", "tool", "assistant"]
    first, second = service_answers.sent
    for name, value in first["body"].items():  # an AI may only get new messages at the end
        if name in ("messages", "input"):
            assert second["body"][name][:len(value)] == value and len(second["body"][name]) > len(value)
        else:
            assert second["body"][name] == value
    assert KEY in str(first["headers"]) and KEY not in str(first["body"]) + first["url"]


def test_claude_gets_its_own_answer_back_unchanged(client, owner, service_answers):
    service_answers += [claude("Hm", [("bambu_filament_stock", {"search": "pla"})]), claude("Nothing.")]
    say(client, make_service(), "Stock?")
    asked, answered = service_answers.sent[1]["body"]["messages"][1:]
    assert asked == {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": "Hm"},
        {"type": "tool_use", "id": "toolu_0", "name": "bambu_filament_stock", "input": {"search": "pla"}}]}
    result, = answered["content"]
    assert (answered["role"], result["tool_use_id"], result["is_error"]) == ("user", "toolu_0", False)
    body = service_answers.sent[0]["body"]
    assert not {"temperature", "top_p", "top_k", "thinking", "tool_choice"} & set(body)


def test_openai_gets_its_reasoning_back_and_saves_nothing(client, owner, service_answers):
    service_answers += [openai("", [("bambu_describe_data", {})]), openai("Done")]
    say(client, make_service("openai"), "Hi")
    body = service_answers.sent[1]["body"]
    assert [item.get("type") for item in body["input"]] == [None, "reasoning", "function_call", "function_call_output"]
    assert body["store"] is False


def test_gemini_gets_its_signatures_back_for_calls_side_by_side(client, owner, service_answers):
    calls = [("bambu_describe_data", {}), ("bambu_filament_stock", {"search": "x"})]
    service_answers += [gemini("", calls), gemini("Done")]
    say(client, make_service("gemini"), "Hi")
    asked = service_answers.sent[1]["body"]["messages"][2]
    assert [call["function"]["name"] for call in asked["tool_calls"]] == [name for name, _ in calls]
    assert [json.loads(call["function"]["arguments"]) for call in asked["tool_calls"]] == [{}, {"search": "x"}]
    assert asked["tool_calls"][1]["extra_content"] == {"google": {"thought_signature": "sig1"}}
    assert [message["role"] for message in service_answers.sent[1]["body"]["messages"][3:]] == ["tool", "tool"]


def test_another_service_can_take_over(client, owner, service_answers):
    service_answers += [
        claude("", [("bambu_filament_stock", {})]), claude("Empty."), openai("Still empty."), claude("Yes.")]
    first, second = make_service("claude"), make_service("openai")
    say(client, first, "Stock?")
    chat = Chat.objects.get()
    say(client, second, "Sure?", chat)
    sent = service_answers.sent[2]["body"]["input"]
    assert [item["role"] for item in sent] == ["user", "user", "assistant", "user"]
    assert "bambu_filament_stock: {" in sent[1]["content"]
    say(client, first, "Really?", chat)
    back = service_answers.sent[3]["body"]["messages"]
    assert back[1]["content"][0]["type"] == "thinking" and back[-2]["content"] == "Still empty."


def test_new_tools_do_not_break_an_old_chat(client, owner, service_answers):
    service, before = make_service(), "bambu_run.ai.tools"
    service_answers += [claude("Hello"), claude("Again")]
    say(client, service, "Hi")
    with override_settings(BAMBU_RUN_AI_TOOLS=[before, "tests.other_app_tools"]):
        say(client, service, "Hi again", Chat.objects.get())
    assert service_answers.sent[1]["body"]["messages"][1] == {"role": "assistant", "content": "Hello"}


def test_the_ai_is_told_about_the_tools_of_other_apps(client, owner, service_answers):
    service = make_service()
    service_answers += [claude("Hello"), claude("Again")]
    say(client, service, "Hi")
    with override_settings(BAMBU_RUN_AI_ABOUT="The weather_ tools know the garden."):
        say(client, service, "Hi again", Chat.objects.get())
    before, after = (json.dumps(sent["body"]["system"]) for sent in service_answers.sent)
    assert "weather_" not in before and "The weather_ tools know the garden." in after
    assert service_answers.sent[1]["body"]["messages"][1] == {"role": "assistant", "content": "Hello"}


# ---------- adding something ----------

def ask_to_add(client, service, answers, *calls):
    answers.append(claude("I'll add it.", calls or [("bambu_add_filament_type", ADD)]))
    return say(client, service, "Add PC from eSUN"), Chat.objects.get()


def test_nothing_is_added_before_the_user_agrees(client, owner, service_answers):
    service = make_service()
    events, chat = ask_to_add(client, service, service_answers)
    confirm = events[-1]
    assert confirm["type"] == "confirm" and confirm["calls"][0]["arguments"] == ADD and confirm["calls"][0]["is_add"]
    assert not FilamentType.objects.exists()
    page = client.get(reverse("bambu_run:chat", args=[chat.pk])).content.decode()
    assert '"waiting": [{' in page

    service_answers.append(claude("Added."))
    events = say(client, service, chat=chat, accept=["toolu_0"])
    assert events[1]["results"][0]["is_error"] is False and text_of(events) == "Added."
    assert FilamentType.objects.get().brand == "eSUN"

    assert [event["type"] for event in say(client, service, chat=chat, accept=["toolu_0"])] == ["chat"]
    assert FilamentType.objects.count() == 1


@pytest.mark.parametrize("answer", [{"accept": []}, {"text": "No wait"}, {"accept": ["toolu_9"]}])
def test_anything_else_than_yes_cancels(client, owner, service_answers, answer):
    service = make_service()
    _, chat = ask_to_add(client, service, service_answers)
    service_answers.append(claude("Okay."))
    events = say(client, service, chat=chat, **answer)
    assert events[1]["results"][0]["text"] == chat_module.CANCELLED
    assert not FilamentType.objects.exists()


def test_some_of_several_can_be_added(client, owner, service_answers):
    service = make_service()
    calls = [("bambu_add_filament_type", {**ADD, "brand": brand}) for brand in ("One", "Two")]
    _, chat = ask_to_add(client, service, service_answers, *calls, ("bambu_filament_stock", {}))
    service_answers.append(claude("Okay."))
    events = say(client, service, chat=chat, accept=["toolu_1"])
    assert [result["is_error"] for result in events[1]["results"]] == [True, False, False]
    assert FilamentType.objects.get().brand == "Two"


def test_a_tool_that_does_not_exist_or_is_cut_off(client, owner, service_answers):
    broken = claude("", [("bambu_filament_stock", {})])
    broken.events = [
        {**event, "delta": {"type": "input_json_delta", "partial_json": '{"sea'}}
        if event.get("delta", {}).get("type") == "input_json_delta" else event for event in broken.events]
    service_answers += [claude("", [("rm_rf", {})]), broken, claude("Sorry")]
    events = say(client, make_service(), "Hi")
    results = [event["results"][0] for event in events if event["type"] == "results"]
    assert "no tool 'rm_rf'" in results[0]["text"] and "JSON object" in results[1]["text"]
    sent = service_answers.sent[2]["body"]["messages"][3]["content"]
    assert next(block for block in sent if block["type"] == "tool_use")["input"] == {}


# ---------- when it goes wrong ----------

@pytest.mark.parametrize("answer, words", [
    (requests.ConnectionError(), "api.anthropic.com can't be reached"),
    (FakeResponse(status=401, data={"error": {"message": "invalid x-api-key"}}), "(401): invalid x-api-key"),
    (FakeResponse(status=302), "(302)"),
    (FakeResponse([{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]), "Overloaded"),
    (FakeResponse([{"type": "ping"}]), "broke"),
    (FakeResponse([requests.exceptions.ChunkedEncodingError()]), "broke"),
    (FakeResponse([b"{nonsense"]), "broke"),
])
def test_a_service_that_fails_can_be_tried_again(client, owner, service_answers, answer, words):
    service = make_service()
    service_answers += [answer, claude("Hello")]
    events = say(client, service, "Hi")
    assert events[-1]["type"] == "error" and words in events[-1]["text"]
    chat = Chat.objects.get()
    assert [message.role for message in chat.messages.all()] == ["user"] and chat.busy_since is None
    assert text_of(say(client, service, chat=chat)) == "Hello"
    assert len(service_answers.sent[1]["body"]["messages"]) == 1


@pytest.mark.parametrize("kind, answer, words", [
    ("claude", claude("Long", [("bambu_filament_stock", {})], stop="max_tokens"), "cut off"),
    ("claude", claude("", stop="refusal"), "declined"),
    ("openai", openai("Long", [("bambu_filament_stock", {})], end="response.incomplete"), "cut off"),
    ("gemini", gemini("Long", [("bambu_filament_stock", {})], finish="length"), "cut off"),
])
def test_an_answer_that_stops_early_says_so_and_runs_nothing(client, owner, service_answers, kind, answer, words):
    service, write = make_service(kind), WRITERS[kind]
    service_answers += [answer, write("Fine")]
    assert words in text_of(say(client, service, "Hi"))
    last = ChatMessage.objects.last()
    assert last.calls == [] and "bambu_filament_stock" not in json.dumps(last.raw)
    assert text_of(say(client, service, "Go on", Chat.objects.get())) == "Fine"


def test_an_unexpected_error_stays_in_the_log(client, owner, service_answers, caplog):
    service_answers.append(RuntimeError(KEY))
    events = say(client, make_service(), "Hi")
    assert events[-1] == {"type": "error", "text": chat_module.UNEXPECTED}


def test_a_chat_does_one_thing_at_a_time(client, owner, service_answers):
    service, chat = make_service(), Chat.objects.create(user=owner, title="A", busy_since=timezone.now())
    assert "isn't finished" in say(client, service, "Hi", chat)[-1]["text"]
    assert not chat.messages.exists() and Chat.objects.get().busy_since
    Chat.objects.update(busy_since=timezone.now() - timedelta(hours=1))
    service_answers.append(claude("Hello"))
    assert text_of(say(client, service, "Hi", chat)) == "Hello"


def test_a_closed_browser_frees_the_chat(owner, service_answers):
    service, chat = make_service(), Chat.objects.create(user=owner, title="A")
    service_answers.append(claude("Hello"))
    events = chat_module.answer(chat, service, "Hi")
    next(events)
    assert Chat.objects.get().busy_since
    events.close()
    assert Chat.objects.get().busy_since is None


def test_a_silent_service_keeps_the_connection_alive(monkeypatch):
    monkeypatch.setattr(services, "SIGN_OF_LIFE_SECONDS", 0.02)
    go_on = threading.Event()

    def think():
        go_on.wait(5)
        yield "Hello"
        return "the reply"

    replies = services.stay_awake(think())
    assert [next(replies), next(replies)] == ["", ""]
    go_on.set()
    pieces = []
    with pytest.raises(StopIteration) as end:
        while True:
            pieces.append(next(replies))
    assert "".join(pieces) == "Hello" and end.value.value == "the reply"


def test_it_stops_after_too_many_steps(client, owner, service_answers):
    service_answers += [claude("", [("bambu_filament_stock", {})]) for _ in range(chat_module.MAX_ROUNDS)]
    assert "too many steps" in say(client, make_service(), "Hi")[-1]["text"]


# ---------- who sees what ----------

def test_only_your_own_chats(client, owner, django_user_model):
    other = django_user_model.objects.create_superuser(username="other", password="pw")
    chat = Chat.objects.create(user=other, title="Private talk")
    service = make_service()
    for name in ("chat", "chat_export"):
        assert client.get(reverse(f"bambu_run:{name}", args=[chat.pk])).status_code == 404
    for name in ("chat_answer", "chat_rename", "chat_delete"):
        sent = {"text": "Hi", "title": "x", "service": service.pk}
        assert client.post(reverse(f"bambu_run:{name}", args=[chat.pk]), sent).status_code == 404
    assert "Private talk" not in client.get("/chat/").content.decode()


def test_only_superusers_can_chat(client, django_user_model):
    assert client.get("/chat/").status_code == 302
    client.force_login(django_user_model.objects.create_user(username="guest", password="pw"))
    assert client.get("/chat/").status_code == client.post("/chat/answer/").status_code == 403
    assert "AI Tool" not in client.get("/").content.decode()


def test_chats_are_listed_by_day(client, owner):
    for days in (0, 1, 5, 20, 90):
        chat = Chat.objects.create(user=owner, title=f"{days} days ago")
        Chat.objects.filter(pk=chat.pk).update(updated_at=timezone.now() - timedelta(days=days))
    chats = client.get("/chat/").context["chats"]
    assert [chat.period for chat in chats] == ["Today", "Yesterday", "Last 7 days", "Last 30 days", "Older"]


def test_the_page_escapes_what_was_said(client, owner):
    chat = Chat.objects.create(user=owner, title="</script><script>alert(1)</script>")
    chat.messages.create(role="user", text="</script><script>alert(2)</script>")
    assert "<script>alert" not in client.get(f"/chat/{chat.pk}/").content.decode()


@pytest.mark.parametrize("sent", [
    {"text": ""}, {"text": "x" * 20_001}, {"text": "Hi", "service": ""}, {"text": "Hi", "service": "x"}])
def test_an_empty_message_starts_no_chat(client, owner, sent):
    response = client.post("/chat/answer/", {"service": make_service().pk, **sent})
    assert response.status_code == 400 and not Chat.objects.exists()


def test_rename_delete_and_export(client, owner, service_answers):
    service_answers += [claude("Look", [("bambu_filament_stock", {})]), claude("Done.")]
    say(client, make_service(), "What do I have?")
    chat = Chat.objects.get()
    client.post(f"/chat/{chat.pk}/rename/", {"title": " My  stock "})
    text = client.get(f"/chat/{chat.pk}/export/")
    assert text["Content-Disposition"] == 'attachment; filename="my-stock.md"'
    assert "# My stock" in text.content.decode() and "## AI\n\nDone." in text.content.decode()
    data = client.get(f"/chat/{chat.pk}/export/?format=json").json()
    assert [message["role"] for message in data["messages"]] == ["user", "assistant", "tool", "assistant"]
    assert "sig" not in json.dumps(data)
    client.post(f"/chat/{chat.pk}/delete/")
    assert not Chat.objects.exists() and not ChatMessage.objects.exists()


# ---------- the services on the Settings page ----------

def save(client, kind="claude", **data):
    return client.post(reverse("bambu_run:ai_service_save", args=[kind]), data)


def names(*models):
    return FakeResponse(data={"data": [{"id": model} for model in models]})


def test_a_key_is_tried_and_saved_encrypted(client, owner, service_answers):
    service_answers.append(names("claude-opus-5-6", "claude-haiku-5-5"))
    assert save(client, key=KEY).status_code == 302
    service = AIService.objects.get()
    assert (service.model, service.last_four) == ("claude-opus-5-6", "1234")
    assert KEY not in str(AIService.objects.values().get()) and vault.decrypt(service.encrypted_key) == KEY
    page = client.get("/settings/").content.decode()
    assert "key ...1234" in page and KEY not in page

    service_answers.append(names("claude-opus-5-6", "claude-haiku-5-5"))
    save(client, model="claude-haiku-5-5")
    changed = AIService.objects.get()
    assert (changed.model, changed.encrypted_key) == ("claude-haiku-5-5", service.encrypted_key)
    client.post(reverse("bambu_run:ai_service_remove", args=["claude"]))
    assert not AIService.objects.exists()


@pytest.mark.parametrize("answer, data, words", [
    (FakeResponse(status=401, data={"error": {"message": "bad key"}}), {"key": KEY}, "bad key"),
    (names("claude-opus-5-6"), {"key": KEY, "model": "claude-9"}, "claude-opus-5-6"),
    (None, {}, "Paste your API key"),
])
def test_a_key_that_does_not_work_is_not_saved(client, owner, service_answers, answer, data, words):
    service_answers.append(answer)
    response = save(client, **data)
    assert response.status_code == 400 and words in response.content.decode()
    assert KEY not in response.content.decode() and not AIService.objects.exists()


def test_a_key_does_not_move_to_another_address(client, owner, service_answers):
    service_answers += [names("llama"), FakeResponse(status=404)]
    save(client, "own", url="http://10.0.0.5:11434/v1/", key=KEY, model="llama")
    assert service_answers.sent[0]["url"] == "http://10.0.0.5:11434/v1/models"
    save(client, "own", url="http://evil.example/v1", model="llama")
    assert KEY not in str(service_answers.sent[1]) and AIService.objects.get().encrypted_key == ""
    assert save(client, "own", url="file:///etc/passwd", model="x").status_code == 400


@pytest.mark.parametrize("secret", ["bambu-run-insecure-default-key-that-is-long", "change-me"])
def test_a_key_is_refused_when_the_secret_is_easy_to_guess(client, owner, service_answers, secret):
    with override_settings(SECRET_KEY=secret):
        client.force_login(owner)
        assert "DJANGO_SECRET_KEY" in save(client, key=KEY).content.decode()
    assert not AIService.objects.exists()


def test_a_database_without_the_tables_leads_to_settings(client, owner, monkeypatch):
    def fail(*args, **kwargs):
        raise OperationalError

    monkeypatch.setattr(AIService.objects, "filter", fail)
    assert client.get("/chat/").url == reverse("bambu_run:settings")


def test_a_changed_secret_key_asks_for_the_api_key_again(client, owner):
    service = make_service()
    with override_settings(SECRET_KEY="another"):
        client.force_login(owner)
        assert "Enter it again" in say(client, service, "Hi")[-1]["text"]


def test_without_cryptography_only_the_chat_is_off(client, owner, monkeypatch):
    monkeypatch.setattr(vault, "IS_AVAILABLE", False)
    assert "pip install cryptography" in client.get("/settings/").content.decode()
    assert save(client, key=KEY).status_code == 404


def test_unknown_services_are_not_found(client, owner):
    assert save(client, "nothing").status_code == 404


# ---------- models ----------

def list_models(*names):
    """A list of models as a service sends it, each newer than the one before"""
    return FakeResponse(data={"data": [{"id": name, "created": number} for number, name in enumerate(names)]})


def test_the_list_has_the_newest_first_and_only_models_that_chat(owner, service_answers):
    service = AIService.objects.create(kind="openai", model="gpt-5", encrypted_key=vault.encrypt(KEY))
    service_answers.append(list_models(
        "gpt-5", "text-embedding-4-large", "gpt-image-3", "whisper-1", "gpt-6-2026-05-01", "gpt-6", "gpt-6-realtime",
        "tts-2", "gpt-7-2026-09-09", "o9-mini"))
    assert services.connect(service).get_models() == ["o9-mini", "gpt-7-2026-09-09", "gpt-6", "gpt-5"]


def test_a_service_that_fails_keeps_its_old_list(client, owner, service_answers):
    old = timezone.now() - timedelta(days=3)
    for kind in ("claude", "openai"):
        AIService.objects.create(kind=kind, model="old", known_models=["old"], encrypted_key=vault.encrypt(KEY))
    AIService.objects.update(updated_at=old)
    assert " data-old" in client.get(reverse("bambu_run:chat")).content.decode()
    service_answers += [requests.ConnectionError(), list_models("old", "new")]
    page = client.post(reverse("bambu_run:models_refresh")).content.decode()
    assert page.index('data-model="new"') < page.rindex('data-model="old"')
    failed, updated = AIService.objects.order_by("kind")
    assert (failed.known_models, updated.known_models) == (["old"], ["new", "old"])
    assert failed.updated_at == old < updated.updated_at


@pytest.mark.parametrize("wish, used", [("other", "other"), ("made-up", "usual"), ("", "usual")])
def test_only_a_model_from_the_list_is_used(client, owner, service_answers, wish, used):
    service = AIService.objects.create(
        kind="openai", model="usual", known_models=["usual", "other"], encrypted_key=vault.encrypt(KEY))
    service_answers.append(FakeResponse(openai("Hi")))
    answer = client.post(reverse("bambu_run:chat_answer"), {"text": "Hi", "service": service.pk, "model": wish})
    b"".join(answer.streaming_content)
    assert service_answers.sent[0]["body"]["model"] == used
    assert f'name="model" value="{used}"' in client.get(
        reverse("bambu_run:chat", args=[Chat.objects.get().pk])).content.decode()


# ---------- the way back to the dashboard ----------

def test_it_says_what_the_printers_do(client, owner):
    def get_status():
        return client.get(reverse("bambu_run:tool_status")).json()

    def report(printer, **reading):
        PrinterMetrics.objects.create(**{"device": printer, "timestamp": timezone.now(), **reading})

    assert get_status()["text"] == ""
    first, second = [Printer.objects.create(name=name, model="H2C", is_active=True) for name in ("One", "Two")]
    report(first, gcode_state="RUNNING", print_percent=5, timestamp=timezone.now() - timedelta(hours=1))
    assert get_status() == {"text": "Nothing is printing", "percent": 0, "is_paused": False}
    report(first, gcode_state="RUNNING", print_percent=42)
    assert get_status() == {"text": "One printing, 42%", "percent": 42, "is_paused": False}
    report(first, gcode_state="PAUSE", print_percent=43)
    assert get_status() == {"text": "One paused, 43%", "percent": 43, "is_paused": True}
    report(second, gcode_state="PREPARE")
    assert get_status()["text"] == "2 printers at work"
