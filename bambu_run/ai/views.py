"""The Settings page: whether AI apps can connect and with which keys, and the AI services of the chat."""

from typing import Any, Dict, List
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db import DatabaseError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache

from ..conf import app_settings
from ..models import AccessKey, AIService, AISettings
from . import ServiceError, vault
from .services import SERVICES, connect

MAX_NAME_LENGTH = 100
MAX_MODELS_SHOWN = 40
MIN_SECRET_LENGTH = 32


@method_decorator(never_cache, name="dispatch")
class SuperuserView(LoginRequiredMixin, UserPassesTestMixin, View):
    """
    A page only a superuser can open: it leads to all data, and to keys that cost money.

    Override ``test_func`` in projects that have their own rules.
    """

    def test_func(self) -> bool:
        return self.request.user.is_superuser


class SettingsView(SuperuserView):
    """
    The Settings page. Making a key shows this page too, because the key is only known right then.
    """

    template_name = "bambu_run/settings.html"
    http_method_names = ["get"]

    def get(self, request: HttpRequest) -> HttpResponse:
        return self.show(request)

    def show(self, request: HttpRequest, **extra: Any) -> HttpResponse:
        context = {"bambu_run_base_template": app_settings.BASE_TEMPLATE, **extra}
        try:
            context.update(self.get_context(request))
        except DatabaseError:
            context["is_unavailable"] = True
        return render(request, self.template_name, context)

    def get_context(self, request: HttpRequest) -> Dict[str, Any]:
        try:
            mcp_url = request.build_absolute_uri(reverse("bambu_run:mcp"))
        except NoReverseMatch:
            mcp_url = None
        return {
            "is_mcp_on": AISettings.load().is_mcp_on,
            "mcp_url": mcp_url,
            "origin": f"{request.scheme}://{request.get_host()}",
            "can_chat": vault.IS_AVAILABLE,
            "services": self._get_services(),
            "keys": list(AccessKey.objects.filter(revoked_at=None).select_related("user")),
        }

    @staticmethod
    def _get_services() -> List[Dict[str, Any]]:
        saved = {service.kind: service for service in AIService.objects.all()}
        return [{"kind": kind, "about": about, "saved": saved.get(kind)} for kind, about in SERVICES.items()]

    def refuse(self, request: HttpRequest, problem: str, **extra: Any) -> HttpResponse:
        response = self.show(request, problem=problem, **extra)
        response.status_code = 400
        return response


class SettingsActionView(SettingsView):
    """A button of the Settings page. A database that can't be written is a message there, not an error page."""

    http_method_names = ["post"]

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        try:
            return self.act(request, *args, **kwargs)
        except DatabaseError:
            return self.refuse(request, "Not saved: the database can't be changed from here.")

    def act(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        raise NotImplementedError


class MCPSwitchView(SettingsActionView):
    """Turn MCP on or off."""

    def act(self, request: HttpRequest) -> HttpResponse:
        AISettings.objects.update_or_create(
            pk=AISettings.load().pk, defaults={"is_mcp_on": request.POST.get("is_on") == "true"})
        return redirect("bambu_run:settings")


class AccessKeyCreateView(SettingsActionView):
    """Make a key for one AI app."""

    def act(self, request: HttpRequest) -> HttpResponse:
        name = request.POST.get("name", "").strip()[:MAX_NAME_LENGTH]
        if not name:
            return self.refuse(request, "Give the key a name, so you know later which app uses it.")
        can_add = request.POST.get("can_add") == "true"
        return self.show(request, new_key=AccessKey.make(request.user, name, can_add), new_key_name=name)


class AccessKeyRevokeView(SettingsActionView):
    """Stop a key from working, right away and for good."""

    def act(self, request: HttpRequest, pk: int) -> HttpResponse:
        key = get_object_or_404(AccessKey, pk=pk, revoked_at=None)
        key.revoked_at = timezone.now()
        key.save(update_fields=["revoked_at"])
        return redirect("bambu_run:settings")


class AIServiceSaveView(SettingsActionView):
    """Save the API key and model of an AI service, after trying them."""

    def act(self, request: HttpRequest, kind: str) -> HttpResponse:
        if kind not in SERVICES or not vault.IS_AVAILABLE:
            raise Http404
        try:
            self._save(request, kind)
        except ServiceError as error:
            return self.refuse(request, f"Not saved. {error}", open_kind=kind)
        return redirect("bambu_run:settings")

    @staticmethod
    def _save(request: HttpRequest, kind: str) -> None:
        about = SERVICES[kind]
        key = request.POST.get("key", "").strip()
        url = "" if about.url else request.POST.get("url", "").strip().rstrip("/")
        service = AIService.objects.filter(kind=kind).first() or AIService(kind=kind)
        if "insecure" in settings.SECRET_KEY or len(settings.SECRET_KEY) < MIN_SECRET_LENGTH:
            raise ServiceError(
                "The secret key of this server is easy to guess, so your API key wouldn't be safe. Set a long random "
                "DJANGO_SECRET_KEY, restart, and try again.")
        if not about.url and (urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).netloc):
            raise ServiceError("Give the address of the service, such as http://192.168.1.20:11434/v1")
        if key or url != service.url:  # a key never goes to another address than it was given for
            service.encrypted_key, service.last_four = vault.encrypt(key), key[-AccessKey.LAST_FOUR:]
        if about.url and not service.encrypted_key:
            raise ServiceError(f"Paste your API key for {about.label}.")
        service.url = url
        service.model = request.POST.get("model", "").strip() or about.model
        service.known_models = connect(service).get_models()
        if not service.model or service.known_models and service.model not in service.known_models:
            names = ", ".join(service.known_models[:MAX_MODELS_SHOWN])
            raise ServiceError(f"Give a model that this key can use{names and f': {names}'}")
        service.save()


class AIServiceRemoveView(SettingsActionView):
    """Forget an AI service and its key. The chats stay."""

    def act(self, request: HttpRequest, kind: str) -> HttpResponse:
        AIService.objects.filter(kind=kind).delete()
        return redirect("bambu_run:settings")
