"""The cards on top of the Spools and Stock pages."""
import pytest
from django.urls import reverse
from django.utils import timezone

from bambu_run.models import Filament, FilamentColor, FilamentStock

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def logged_in(client, django_user_model) -> None:
    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))


def add_spool(color: str, percent: int, **fields) -> Filament:
    values = {"type": "PLA", "sub_type": "PLA Basic", "brand": "Bambu Lab", "tray_uuid": color,
              "initial_weight_grams": 1000, **fields}
    return Filament.objects.create(color=color, remaining_percent=percent, **values)


@pytest.fixture
def spools() -> None:
    add_spool("Full", 100)
    add_spool("Half", 50, initial_weight_grams=250)
    add_spool("Low", 19)
    add_spool("Used up", 0)
    add_spool("Past empty", -6)
    add_spool("Unknown", -1, tray_uuid=None)
    add_spool("Depleted", 15, depleted_at=timezone.now())


def listed(client, **params) -> set:
    return {spool.color for spool in client.get(reverse("bambu_run:filament_list"), params).context["filaments"]}


def test_low_and_empty_spools_are_counted_apart(client, spools):
    context = client.get(reverse("bambu_run:filament_list")).context
    assert (context["total_spools"], context["low_filaments"], context["empty_spools"]) == (7, 1, 2)


def test_filament_left_adds_up_what_is_known(client, spools):
    """1000 + 125 + 190 g. Empty, unknown and depleted spools add nothing."""
    response = client.get(reverse("bambu_run:filament_list"))
    assert response.context["kilograms_left"] == pytest.approx(1.315)
    assert "1.3 kg" in response.content.decode()


def test_a_card_shows_the_same_spools_as_it_counts(client, spools):
    assert listed(client, loaded="low") == {"Low"}
    assert listed(client, loaded="empty") == {"Used up", "Past empty"}
    html = client.get(reverse("bambu_run:filament_list")).content.decode()
    assert 'href="?loaded=low"' in html and 'href="?loaded=empty"' in html


def test_without_spools_there_is_nothing_left(client):
    response = client.get(reverse("bambu_run:filament_list"))
    assert response.context["kilograms_left"] == 0
    assert "Filament Left" not in response.content.decode()


def test_running_out_means_no_box_and_almost_nothing_open(client):
    for name, boxes in (("Boxed", 1), ("Sold out", 0)):
        color = FilamentColor.objects.create(
            color_name=name, color_code=f"00000{boxes}", filament_type="PLA", filament_sub_type="PLA Basic")
        FilamentStock.objects.create(filament_color=color, sealed_count=boxes)
    add_spool("Boxed", 5, color_hex="#000001")
    add_spool("Nearly gone", 10)
    add_spool("Two halves", 12, tray_uuid="a")
    add_spool("Two halves", 12, tray_uuid="b")
    add_spool("Unknown", -1, tray_uuid=None)
    context = client.get(reverse("bambu_run:stock_list")).context
    assert {product.color_name for product in context["products"] if product.is_running_out} == {
        "Sold out", "Nearly gone"}
    assert context["total_running_out"] == 2
