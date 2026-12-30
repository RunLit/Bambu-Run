"""
The chat page in a real browser, with a pretend AI service.

Skipped when Playwright is not installed. To run it::

    pip install playwright && playwright install chromium
    pytest tests/test_chat_browser.py
"""
import os

import pytest

from bambu_run.ai import services
from bambu_run.ai.services import Reply
from bambu_run.models import AIService, Chat, FilamentType

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"  # Playwright runs an event loop in this thread
TIMEOUT_MS = 10_000
TRICKS = """**Two** spools:

| Color | Left |
|---|---|
| Black | 40% |

<img src=x onerror="window.tricked = 1"><script>window.tricked = 1</script>
![photo](https://evil.example/?data=1) [click](javascript:window.tricked=1) [stock](/filaments/stock/)
"""


def add(brand):
    return {"id": brand, "name": "bambu_add_filament_type", "arguments": {"type": "PC", "brand": brand}}


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("BROWSER_CHANNEL"))
        yield browser
        browser.close()


@pytest.fixture
def replies(monkeypatch):
    """What the pretend service says, one after the other"""
    replies = []

    def ask(self, system, messages, tools, made_by):
        reply = replies.pop(0)
        yield from reply.text.splitlines(keepends=True)
        return reply

    monkeypatch.setattr(services.CompletionsConnection, "ask", ask)
    return replies


@pytest.fixture
def page(browser, live_server, client, django_user_model):
    AIService.objects.create(kind="own", model="pretend", url="http://127.0.0.1:9/v1")
    client.force_login(django_user_model.objects.create_superuser(username="owner", password="pw"))
    context = browser.new_context()
    context.add_cookies([{"name": "sessionid", "value": client.cookies["sessionid"].value, "url": live_server.url}])
    page = context.new_page()
    page.set_default_timeout(TIMEOUT_MS)
    page.goto(f"{live_server.url}/chat/")
    yield page
    context.close()


def say(page, text):
    page.get_by_label("Your message").fill(text)
    page.keyboard.press("Enter")


def test_an_answer_is_shown_without_its_tricks(page, replies):
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    replies.append(Reply(TRICKS))
    say(page, "What do I have?")
    expect(page.locator("#chat-rename")).to_be_attached()  # the page has loaded the saved chat
    answer = page.locator(".chat-ai")
    expect(answer.locator("strong")).to_have_text("Two")
    expect(answer.locator("td")).to_have_text(["Black", "40%"])
    assert answer.locator("img, script").count() == 0
    links = answer.locator("a").evaluate_all("links => links.map(link => link.getAttribute('href'))")
    assert links == ["https://evil.example/?data=1", "/filaments/stock/"]  # a link does nothing by itself
    assert page.evaluate("window.tricked") is None and not any("evil" in url for url in asked)
    expect(page.locator(".chat-list .nav-link")).to_have_text("What do I have?")


def test_only_what_is_ticked_is_added(page, replies):
    replies += [Reply("I'll add these.", [add("One"), add("Two")]), Reply("Done.")]
    say(page, "Add two")
    expect(page.locator(".chat-confirm")).to_contain_text("One")
    assert not FilamentType.objects.exists()
    page.reload()
    page.locator(".chat-confirm input").first.uncheck()
    page.get_by_role("button", name="Add", exact=True).click()
    expect(page.locator(".chat-ai").last).to_have_text("Done.")
    expect(page.locator(".chat-step summary").first).to_contain_text("cancelled")
    assert [filament_type.brand for filament_type in FilamentType.objects.all()] == ["Two"]


def test_a_failed_answer_can_be_tried_again(page, replies):
    say(page, "Hi")  # there is no reply, so it fails
    expect(page.locator(".alert")).to_contain_text("Something went wrong")
    replies.append(Reply("Hello."))
    page.get_by_role("button", name="Try again").click()
    expect(page.locator(".chat-ai")).to_have_text("Hello.")
    assert Chat.objects.get().messages.count() == 2


def test_a_long_title_stays_in_its_column(page, replies):
    replies.append(Reply("Hello."))
    say(page, "Which of my filaments did I use the most this year, and how much of it is left?")
    link = page.locator(".chat-list .nav-link").bounding_box()
    column, chat = page.locator(".chat-list").bounding_box(), page.locator(".chat-main").bounding_box()
    assert link["x"] + link["width"] < column["x"] + column["width"] <= chat["x"] + 1


def test_delete_asks_first(page, replies):
    replies.append(Reply("Hello."))
    say(page, "Hi")
    page.locator(".chat-main .dropdown > button").click()
    page.get_by_role("button", name="Delete").click()
    page.locator("#chat-delete.show").get_by_role("button", name="Delete").click()
    expect(page.locator("#chat-title")).to_have_text("New chat")
    assert not Chat.objects.exists()
