"""Marking a spool as depleted by hand, for when the printer still reports some filament on it."""
from datetime import datetime, timezone

import pytest
from django.urls import reverse

from bambu_run import stock
from bambu_run.management.commands.bambu_collector import Command
from bambu_run.models import Filament


@pytest.fixture
def user_client(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))
    return client


@pytest.fixture
def spool(db):
    return Filament.objects.create(
        type="PLA", sub_type="PLA Basic", brand="Bambu Lab", color="Red", color_hex="#FF0000",
        tray_uuid="A" * 32, remaining_percent=7, initial_weight_grams=1000, remaining_weight_grams=70)


def mark(client, spool, depleted="1", **extra):
    return client.post(reverse("bambu_run:filament_deplete", args=[spool.pk]), {"depleted": depleted, **extra})


def test_mark_and_undo_keep_the_reported_amount(user_client, spool):
    mark(user_client, spool)
    spool.refresh_from_db()
    assert spool.is_depleted
    assert (spool.remaining_percent, spool.remaining_weight_grams) == (7, 70)

    mark(user_client, spool, depleted="0")
    spool.refresh_from_db()
    assert not spool.is_depleted
    assert (spool.remaining_percent, spool.remaining_weight_grams) == (7, 70)


def test_marking_twice_keeps_the_first_date(user_client, spool):
    first = datetime(2026, 1, 1, tzinfo=timezone.utc)
    Filament.objects.filter(pk=spool.pk).update(depleted_at=first)
    mark(user_client, spool)
    spool.refresh_from_db()
    assert spool.depleted_at == first


def test_printer_updates_do_not_clear_the_mark(user_client, spool):
    mark(user_client, spool)
    spool.refresh_from_db()
    Command()._update_filament_status(spool, 0, 6, {"ams_unit_id": 0})
    spool.refresh_from_db()
    assert spool.is_depleted
    assert spool.remaining_percent == 6


def test_bad_requests_change_nothing(user_client, spool, client):
    assert mark(user_client, spool, depleted="maybe").status_code == 400
    assert user_client.get(reverse("bambu_run:filament_deplete", args=[spool.pk])).status_code == 405
    user_client.logout()
    assert "login" in mark(user_client, spool).url
    spool.refresh_from_db()
    assert not spool.is_depleted


def test_returns_to_the_page_it_was_pressed_on(user_client, spool):
    page = reverse("bambu_run:filament_list") + "?type=PLA&page=2"
    assert mark(user_client, spool, next=page).url == f"{page}#spool-{spool.pk}"
    assert mark(user_client, spool, next="https://evil.example/").url.startswith(reverse("bambu_run:filament_list"))
    assert mark(user_client, spool, next="//evil.example/").url.startswith(reverse("bambu_run:filament_list"))


@pytest.mark.parametrize("page", ["filament_list", "filament_detail"])
def test_button_changes_to_undo(user_client, spool, page):
    url = reverse(f"bambu_run:{page}", args=[spool.pk] if page == "filament_detail" else [])
    before = user_client.get(url).content.decode()
    assert "Deplete</button>" in before and "Yes, undo" not in before
    mark(user_client, spool)
    after = user_client.get(url).content.decode()
    assert "Deplete</button>" not in after
    assert "Depleted" in after and "Yes, undo" in after


def test_filter_and_low_count(user_client, spool):
    Filament.objects.create(type="PLA", brand="B", color="Blue", remaining_percent=5)
    mark(user_client, spool)
    context = user_client.get(reverse("bambu_run:filament_list"), {"loaded": "depleted"}).context
    assert [s.pk for s in context["filaments"]] == [spool.pk]
    assert context["low_filaments"] == 1


def test_depleted_spool_is_not_counted_as_opened_stock(user_client, spool):
    assert [product.opened for product in stock.list_products()] == [1]
    mark(user_client, spool)
    assert stock.list_products() == []


@pytest.mark.parametrize("page", ["filament_list", "filament_detail"])
def test_deplete_opens_a_window_instead_of_submitting(user_client, spool, page):
    url = reverse(f"bambu_run:{page}", args=[spool.pk] if page == "filament_detail" else [])
    html = user_client.get(url).content.decode()
    button = html[:html.index("Deplete</button>")].rsplit("<button", 1)[1]
    assert 'type="button"' in button and 'data-coreui-target="#deplete-dialog"' in button
    assert html.count('id="deplete-dialog"') == 1


def test_new_spool_without_rfid_does_not_reuse_a_depleted_one(user_client, spool):
    Filament.objects.filter(pk=spool.pk).update(tray_uuid=None)
    tray = {"tray_id": 0, "ams_unit_id": 0, "type": "PLA", "sub_type": "PLA Basic", "color": "FF0000FF"}
    assert Command()._match_spool_without_rfid(tray, [tray]) == spool
    mark(user_client, spool)
    assert Command()._match_spool_without_rfid(tray, [tray]) is None


def test_depleted_spool_still_in_its_slot_is_not_duplicated(user_client, spool):
    Filament.objects.filter(pk=spool.pk).update(
        tray_uuid=None, is_loaded_in_ams=True, ams_unit_id=0, current_tray_id=0)
    mark(user_client, spool)
    tray = {"tray_id": 0, "ams_unit_id": 0, "type": "PLA", "sub_type": "PLA Basic", "color": "FF0000FF"}
    assert Command()._match_spool_without_rfid(tray, [tray]) == spool


@pytest.mark.urls("tests.urls_without_stock")
@pytest.mark.parametrize("page", ["filament_list", "filament_detail"])
def test_project_without_the_new_url_shows_no_button(user_client, spool, page):
    response = user_client.get(reverse(f"bambu_run:{page}", args=[spool.pk] if page == "filament_detail" else []))
    assert response.status_code == 200
    assert "Deplete</button>" not in response.content.decode()
