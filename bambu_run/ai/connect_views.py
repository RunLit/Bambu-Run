"""The page that connects an AI agent, such as Claude Code, to the MCP server of Bambu Run."""

from typing import Any

from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse

from ..models import AccessKey, AISettings
from .chat_views import ToolPageView
from .views import SuperuserView

MAX_NAME_LENGTH = 100


class ConnectView(ToolPageView):
    """The steps for each agent. Making a key shows this page too, because the key is only known right then."""

    http_method_names = ["get"]

    def get(self, request: HttpRequest) -> HttpResponse:
        return self.show_steps(request, request.GET.get("app", ""))

    def show_steps(self, request: HttpRequest, app: str, **extra: Any) -> HttpResponse:
        """
        :param app: the agent to open, one of the ``data-app`` names in the template
        """
        try:
            is_mcp_on = AISettings.load().is_mcp_on
        except DatabaseError:
            is_mcp_on = False
        return self.show(
            request, "bambu_run/connect.html", app=app, is_mcp_on=is_mcp_on,
            mcp_url=request.build_absolute_uri(reverse("bambu_run:mcp")),
            origin=f"{request.scheme}://{request.get_host()}", **extra)


class AccessKeyCreateView(ConnectView):
    """Make a key for one AI agent."""

    http_method_names = ["post"]

    def post(self, request: HttpRequest) -> HttpResponse:
        app, name = request.POST.get("app", ""), request.POST.get("name", "").strip()[:MAX_NAME_LENGTH]
        if not name:
            return self._refuse(request, app, "Give the key a name, so you know later which agent uses it.")
        try:
            if not AISettings.load().is_mcp_on:
                return self._refuse(request, app, "Turn on the MCP server first.")
            key = AccessKey.make(request.user, name, request.POST.get("can_add") == "true")
        except DatabaseError:
            return self._refuse(request, app, "Not saved: the database can't be changed from here.")
        record = AccessKey.objects.get(key_hash=AccessKey.hash(key))
        return self.show_steps(request, app, new_key=key, new_key_pk=record.pk)

    def _refuse(self, request: HttpRequest, app: str, problem: str) -> HttpResponse:
        response = self.show_steps(request, app, problem=problem)
        response.status_code = 400
        return response


class AccessKeyUsedView(SuperuserView):
    """Whether an agent has used its key yet"""

    http_method_names = ["get"]

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        return JsonResponse({"is_used": get_object_or_404(AccessKey, pk=pk).last_used_at is not None})
