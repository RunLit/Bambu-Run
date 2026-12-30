from django.apps import AppConfig
from django.core import checks


class BambuRunConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "bambu_run"
    verbose_name = "Bambu Run"

    def ready(self) -> None:
        from .ai.registry import check_tools  # the models can't be imported earlier
        checks.register(check_tools)
