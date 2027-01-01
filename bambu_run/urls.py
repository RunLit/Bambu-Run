from django.urls import path, re_path
from . import views
from .ai import chat_views, connect_views, views as ai_views
from .ai.protocol import MCPView

app_name = "bambu_run"

urlpatterns = [
    path("", views.PrinterDashboardView.as_view(), name="printer_dashboard"),
    path("printer/<int:pk>/", views.PrinterDashboardView.as_view(), name="printer_dashboard"),
    path("api/printer/", views.PrinterDataAPIView.as_view(), name="printer_api"),
    path("api/printer/<int:pk>/", views.PrinterDataAPIView.as_view(), name="printer_api"),

    # Filament Inventory routes
    path("filaments/", views.FilamentListView.as_view(), name="filament_list"),
    path("api/filaments/<int:pk>/usage/", views.FilamentUsageDataAPIView.as_view(), name="filament_usage_api"),
    path("filaments/add/", views.FilamentCreateView.as_view(), name="filament_create"),
    path("filaments/<int:pk>/", views.FilamentDetailView.as_view(), name="filament_detail"),
    path("filaments/<int:pk>/edit/", views.FilamentUpdateView.as_view(), name="filament_update"),
    path("filaments/<int:pk>/delete/", views.FilamentDeleteView.as_view(), name="filament_delete"),
    path("filaments/<int:pk>/deplete/", views.FilamentDepleteView.as_view(), name="filament_deplete"),

    # Sealed stock routes
    path("filaments/stock/", views.StockListView.as_view(), name="stock_list"),
    path("filaments/stock/add/", views.StockAddView.as_view(), name="stock_add"),
    path("filaments/stock/apply/", views.StockApplyView.as_view(), name="stock_apply"),
    path("filaments/stock/<int:pk>/open/", views.StockOpenView.as_view(), name="stock_open"),
    path("filaments/stock/changes/<int:pk>/undo/", views.StockUndoView.as_view(), name="stock_undo"),
    path("filaments/stock/changes/<int:pk>/answer/", views.StockAnswerView.as_view(), name="stock_answer"),

    # Spotlight routes
    path("filaments/spotlight/", views.SpotlightView.as_view(), name="spotlight"),
    path("filaments/spotlight/preview/", views.SpotlightPreviewView.as_view(), name="spotlight_preview"),
    path("filaments/spotlight/add/", views.SpotlightSaveView.as_view(), name="spotlight_add"),
    path("filaments/spotlight/<int:pk>/edit/", views.SpotlightSaveView.as_view(), name="spotlight_edit"),
    path("filaments/spotlight/<int:pk>/move/", views.SpotlightMoveView.as_view(), name="spotlight_move"),
    path("filaments/spotlight/<int:pk>/remove/", views.SpotlightRemoveView.as_view(), name="spotlight_remove"),

    # FilamentColor management routes
    path("filament-colors/", views.FilamentColorListView.as_view(), name="filament_color_list"),
    path("filament-colors/add/", views.FilamentColorCreateView.as_view(), name="filament_color_create"),
    path("filament-colors/<int:pk>/edit/", views.FilamentColorUpdateView.as_view(), name="filament_color_update"),
    path("filament-colors/<int:pk>/delete/", views.FilamentColorDeleteView.as_view(), name="filament_color_delete"),

    # FilamentType management routes
    path("filament-types/", views.FilamentTypeListView.as_view(), name="filament_type_list"),
    path("filament-types/add/", views.FilamentTypeCreateView.as_view(), name="filament_type_create"),
    path("filament-types/<int:pk>/edit/", views.FilamentTypeUpdateView.as_view(), name="filament_type_update"),
    path("filament-types/<int:pk>/delete/", views.FilamentTypeDeleteView.as_view(), name="filament_type_delete"),

    # Settings, and the address for AI agents
    path("settings/", ai_views.SettingsView.as_view(), name="settings"),
    path("settings/mcp/", ai_views.MCPSwitchView.as_view(), name="mcp_switch"),
    path("settings/keys/add/", connect_views.AccessKeyCreateView.as_view(), name="access_key_create"),
    path("settings/keys/<int:pk>/revoke/", ai_views.AccessKeyRevokeView.as_view(), name="access_key_revoke"),
    path("settings/keys/<int:pk>/used/", connect_views.AccessKeyUsedView.as_view(), name="access_key_used"),
    path("settings/services/<slug:kind>/", ai_views.AIServiceSaveView.as_view(), name="ai_service_save"),
    path("settings/services/<slug:kind>/remove/", ai_views.AIServiceRemoveView.as_view(), name="ai_service_remove"),
    re_path(r"^mcp/?$", MCPView.as_view(), name="mcp"),

    # AI Tool
    path("chat/", chat_views.ChatView.as_view(), name="chat"),
    path("chat/connect/", connect_views.ConnectView.as_view(), name="connect"),
    path("chat/models/", chat_views.ModelsRefreshView.as_view(), name="models_refresh"),
    path("chat/status/", chat_views.ToolStatusView.as_view(), name="tool_status"),
    path("chat/answer/", chat_views.ChatAnswerView.as_view(), name="chat_answer"),
    path("chat/<int:pk>/", chat_views.ChatView.as_view(), name="chat"),
    path("chat/<int:pk>/answer/", chat_views.ChatAnswerView.as_view(), name="chat_answer"),
    path("chat/<int:pk>/rename/", chat_views.ChatRenameView.as_view(), name="chat_rename"),
    path("chat/<int:pk>/delete/", chat_views.ChatDeleteView.as_view(), name="chat_delete"),
    path("chat/<int:pk>/export/", chat_views.ChatExportView.as_view(), name="chat_export"),
]
