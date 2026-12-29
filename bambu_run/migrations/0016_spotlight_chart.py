from django.db import migrations, models

DEMO_CHARTS = [
    {"measure": "weeks_left", "group_by": "product", "period": "90d", "chart": "bars"},
    {"measure": "used", "group_by": "month", "period": "12m", "chart": "columns"},
    {"measure": "used", "group_by": "color", "period": "12m", "chart": "bars"},
    {"measure": "prints", "group_by": "hour", "period": "12m", "chart": "heatmap", "split_by": "weekday"},
    {"measure": "fail_rate", "group_by": "month", "period": "12m", "chart": "columns"},
]


def add_demo_charts(apps, schema_editor):
    """Fill the page with a few charts, so there is something to look at. The user can remove them."""
    apps.get_model("bambu_run", "SpotlightChart").objects.bulk_create(
        apps.get_model("bambu_run", "SpotlightChart")(
            position=position, options={"split_by": "", "also": "", "only": "", **options})
        for position, options in enumerate(DEMO_CHARTS)
    )


class Migration(migrations.Migration):

    dependencies = [
        ("bambu_run", "0015_spool_history_index"),
    ]

    operations = [
        migrations.CreateModel(
            name="SpotlightChart",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(
                    blank=True, help_text="Empty to let the numbers write the heading", max_length=80)),
                ("options", models.JSONField(
                    default=dict, help_text="What the chart shows, see bambu_run.spotlight")),
                ("position", models.PositiveIntegerField(default=0, help_text="Place on the page, lowest first")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "Spotlight Chart",
                "verbose_name_plural": "Spotlight Charts",
                "db_table": "infrastructure_spotlight_chart",
                "ordering": ["position", "pk"],
            },
        ),
        migrations.RunPython(add_demo_charts, migrations.RunPython.noop),
    ]
