"""The pages of AI Tool. Everybody sees only their own chats."""

import json
import logging
from datetime import timedelta
from typing import Any, Dict, Iterator, List, Optional
from zoneinfo import ZoneInfo

from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from ..conf import app_settings
from ..models import AIService, Chat, Printer, PrinterMetrics
from . import ServiceError
from .chat import answer, describe_calls, export_json, export_markdown, get_waiting_calls
from .services import SERVICES, connect
from .tools import STALE_AFTER
from .views import SuperuserView

logger = logging.getLogger(__name__)

MAX_TEXT_LENGTH = 20_000
#: After this long the page asks the services again which models they have
MODELS_LAST = timedelta(days=1)
#: What a printer reports while it works on a print
AT_WORK = ("PREPARE", "RUNNING", "PAUSE")
#: Headings in the list of chats, with the most days ago each goes
PERIODS = ((0, "Today"), (1, "Yesterday"), (7, "Last 7 days"), (30, "Last 30 days"))


class ToolPageView(SuperuserView):
    """What the pages of AI Tool share: the list of chats, and the way back to the dashboard"""

    def show(self, request: HttpRequest, template: str, **extra: Any) -> HttpResponse:
        """Show a page, or Settings when the database can't be read: that page says what to do."""
        try:
            context = {"chats": self._get_chats(request), "status": get_status(), **extra}
        except DatabaseError:
            return redirect("bambu_run:settings")
        return render(request, template, {"bambu_run_base_template": app_settings.BASE_TEMPLATE, **context})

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

    def get_chat(self, pk: int) -> Chat:
        return get_object_or_404(Chat, pk=pk, user=self.request.user)


def get_status() -> Dict[str, Any]:
    """Return what the printers do now as one short text, and how far the first print is."""
    printers = Printer.objects.filter(is_active=True)
    at_work = []
    for printer in printers:
        now = PrinterMetrics.objects.filter(device=printer).order_by("-timestamp").first()
        if now and now.gcode_state in AT_WORK and timezone.now() - now.timestamp < STALE_AFTER:
            at_work.append((printer.name, now))
    if not at_work:
        return {"text": "Nothing is printing" if printers else "", "percent": 0, "is_paused": False}
    name, now = at_work[0]
    is_paused, percent = now.gcode_state == "PAUSE", now.print_percent or 0
    text = f"{name} {'paused' if is_paused else 'printing'}, {percent}%"
    if len(at_work) > 1:
        text = f"{len(at_work)} printers at work"
    return {"text": text, "percent": percent, "is_paused": is_paused}


def get_services() -> List[Dict[str, Any]]:
    """Return the services that are set up, with their models, for the menu of the message box."""
    return [
        {"pk": service.pk, "label": SERVICES[service.kind].label, "model": service.model,
         "models": list(dict.fromkeys([*service.known_models, service.model])),
         "updated_at": service.updated_at, "is_old": timezone.now() - service.updated_at > MODELS_LAST}
        for service in AIService.objects.filter(kind__in=SERVICES)]


class ToolStatusView(SuperuserView):
    """The text on the way back to the dashboard, for a page that stays open"""

    http_method_names = ["get"]

    def get(self, request: HttpRequest) -> HttpResponse:
        return JsonResponse(get_status())


class ModelsRefreshView(SuperuserView):
    """Ask every service which models it has now, and return the menu. A service that fails keeps its old list."""

    http_method_names = ["post"]

    def post(self, request: HttpRequest) -> HttpResponse:
        for service in AIService.objects.filter(kind__in=SERVICES):
            try:
                service.known_models = connect(service).get_models() or service.known_models
            except ServiceError as error:
                logger.warning("The models of %s stay as they were: %s", service.kind, error)
                continue
            service.save(update_fields=["known_models", "updated_at"])
        return render(request, "bambu_run/_ai_models.html", {"services": get_services()})


class ChatView(ToolPageView):
    """The chat page, with a new chat or an old one"""

    http_method_names = ["get"]

    def get(self, request: HttpRequest, pk: Optional[int] = None) -> HttpResponse:
        try:
            services = get_services()
        except DatabaseError:
            return redirect("bambu_run:settings")
        chat = self.get_chat(pk) if pk else None
        picked = chat.service if chat else None
        return self.show(
            request, "bambu_run/chat.html", chat=chat, services=services,
            picked_service=picked, picked_model=picked and (chat.model or picked.model),
            history=self._describe(chat) if chat else {"messages": [], "waiting": []})

    @staticmethod
    def _describe(chat: Chat) -> Dict[str, List[Dict[str, Any]]]:
        messages = [
            {"role": message.role, "text": message.text, "calls": message.calls, "results": message.results}
            for message in chat.messages.all()]
        return {"messages": messages, "waiting": describe_calls(get_waiting_calls(chat))}


class ChatAnswerView(ToolPageView):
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
        model = request.POST.get("model", "")
        if model not in (service.model, *service.known_models):
            model = chat.model if chat.service == service else ""
        if not chat.pk or (chat.service, chat.model) != (service, model):
            chat.service, chat.model = service, model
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


class ChatRenameView(ToolPageView):
    http_method_names = ["post"]

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        chat = self.get_chat(pk)
        title = " ".join(request.POST.get("title", "").split())[:Chat.MAX_TITLE_LENGTH]
        if title:
            Chat.objects.filter(pk=chat.pk).update(title=title)
        return redirect("bambu_run:chat", pk=chat.pk)


class ChatDeleteView(ToolPageView):
    http_method_names = ["post"]

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        self.get_chat(pk).delete()
        return redirect("bambu_run:chat")


class ChatExportView(ToolPageView):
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
