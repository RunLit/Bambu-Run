"""The pages of the chat. Everybody sees only their own chats."""

import json
from typing import Any, Dict, Iterator, List, Optional
from zoneinfo import ZoneInfo

from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from ..conf import app_settings
from ..models import AIService, Chat
from .chat import answer, describe_calls, export_json, export_markdown, get_waiting_calls
from .services import SERVICES
from .views import SuperuserView

MAX_TEXT_LENGTH = 20_000
#: Headings in the list of chats, with the most days ago each goes
PERIODS = ((0, "Today"), (1, "Yesterday"), (7, "Last 7 days"), (30, "Last 30 days"))


class ChatPageView(SuperuserView):
    """What the pages of one chat share"""

    def get_chat(self, pk: int) -> Chat:
        return get_object_or_404(Chat, pk=pk, user=self.request.user)


class ChatView(ChatPageView):
    """The chat page, with a new chat or an old one"""

    template_name = "bambu_run/chat.html"
    http_method_names = ["get"]

    def get(self, request: HttpRequest, pk: Optional[int] = None) -> HttpResponse:
        try:
            services = [
                {"pk": service.pk, "label": SERVICES[service.kind].label, "model": service.model}
                for service in AIService.objects.filter(kind__in=SERVICES)]
        except DatabaseError:  # a read-only database without these tables: Settings says so
            return redirect("bambu_run:settings")
        chat = self.get_chat(pk) if pk else None
        return render(request, self.template_name, {
            "bambu_run_base_template": app_settings.BASE_TEMPLATE,
            "chats": self._get_chats(request),
            "chat": chat,
            "services": services,
            "history": self._describe(chat) if chat else {"messages": [], "waiting": []},
        })

    @staticmethod
    def _get_chats(request: HttpRequest) -> List[Chat]:
        """Return the chats of the user, the last used first, each with a ``period`` as the heading in the list."""
        zone = ZoneInfo(app_settings.TIMEZONE)
        today = timezone.localdate(timezone=zone)
        chats = list(Chat.objects.filter(user=request.user))
        for chat in chats:
            days = (today - timezone.localdate(chat.updated_at, zone)).days
            chat.period = next((name for limit, name in PERIODS if days <= limit), "Older")
        return chats

    @staticmethod
    def _describe(chat: Chat) -> Dict[str, List[Dict[str, Any]]]:
        messages = [
            {"role": message.role, "text": message.text, "calls": message.calls, "results": message.results}
            for message in chat.messages.all()]
        return {"messages": messages, "waiting": describe_calls(get_waiting_calls(chat))}


class ChatAnswerView(ChatPageView):
    """
    Take what the user said or agreed to, and stream what happens as lines of JSON.

    The first message starts a new chat. See :func:`bambu_run.ai.chat.answer`.
    """

    http_method_names = ["post"]

    def post(self, request: HttpRequest, pk: Optional[int] = None) -> HttpResponse:
        text = request.POST.get("text", "").strip()
        picked = request.POST.get("service", "")
        service = AIService.objects.filter(pk=picked, kind__in=SERVICES).first() if picked.isdigit() else None
        if not service:
            return JsonResponse({"error": "Pick an AI service."}, status=400)
        if len(text) > MAX_TEXT_LENGTH or not (text or pk):
            return JsonResponse({"error": f"Write something, up to {MAX_TEXT_LENGTH:,} characters."}, status=400)
        if pk:
            chat = self.get_chat(pk)
        else:
            chat = Chat(user=request.user, title=" ".join(text.split())[:Chat.MAX_TITLE_LENGTH])
        if chat.service != service:
            chat.service = service
            chat.save()
        response = StreamingHttpResponse(
            self._stream(chat, service, text, request.POST.getlist("accept")), content_type="application/x-ndjson")
        response["X-Accel-Buffering"] = "no"  # nginx would keep the answer back until it is complete
        return response

    @staticmethod
    def _stream(chat: Chat, service: AIService, text: str, accepted: List[str]) -> Iterator[str]:
        about = {
            "type": "chat", "title": chat.title, "url": reverse("bambu_run:chat", args=[chat.pk]),
            "answer_url": reverse("bambu_run:chat_answer", args=[chat.pk])}
        yield f"{json.dumps(about)}\n"
        for event in answer(chat, service, text, accepted):
            yield f"{json.dumps(event)}\n"


class ChatRenameView(ChatPageView):
    http_method_names = ["post"]

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        chat = self.get_chat(pk)
        title = " ".join(request.POST.get("title", "").split())[:Chat.MAX_TITLE_LENGTH]
        if title:
            Chat.objects.filter(pk=chat.pk).update(title=title)
        return redirect("bambu_run:chat", pk=chat.pk)


class ChatDeleteView(ChatPageView):
    http_method_names = ["post"]

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        self.get_chat(pk).delete()
        return redirect("bambu_run:chat")


class ChatExportView(ChatPageView):
    """Download a chat: Markdown to read or give to another AI, or JSON for a program."""

    http_method_names = ["get"]

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        chat = self.get_chat(pk)
        name = slugify(chat.title) or "chat"
        if request.GET.get("format") == "json":
            response = JsonResponse(export_json(chat), json_dumps_params={"indent": 2, "ensure_ascii": False})
            name += ".json"
        else:
            response = HttpResponse(export_markdown(chat), content_type="text/markdown; charset=utf-8")
            name += ".md"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response
