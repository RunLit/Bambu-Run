"""The Settings page: whether AI apps can connect, and with which keys."""

from typing import Any, Dict

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache

from ..conf import app_settings
from ..models import AccessKey, AISettings

MAX_NAME_LENGTH = 100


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
            "keys": list(AccessKey.objects.filter(revoked_at=None).select_related("user")),
        }

    def refuse(self, request: HttpRequest, problem: str) -> HttpResponse:
        response = self.show(request, problem=problem)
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
