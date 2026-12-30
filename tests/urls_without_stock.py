"""A project that lists the bambu_run URLs itself can lag behind a new page."""
from django.urls import include, path

from bambu_run.urls import urlpatterns as bambu_patterns

NEW_PAGES = ("stock_", "filament_deplete", "settings", "mcp", "chat", "connect", "tool_", "models_", "access_key",
             "ai_service")
without_stock = [pattern for pattern in bambu_patterns if not (pattern.name or "").startswith(NEW_PAGES)]

urlpatterns = [path("", include((without_stock, "bambu_run")))]
