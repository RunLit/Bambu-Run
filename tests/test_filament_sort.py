"""Sorting the inventory by clicking a column header."""
from datetime import datetime, timezone

import pytest
from django.urls import reverse

from bambu_run.models import Filament


@pytest.fixture
def user_client(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))
    for color, brand, sub_type, remaining, tray, used in [
        ("red", "eSUN", None, 5, None, None),
        ("Blue", "Bambu Lab", "PLA Silk", 100, 1, 2),
        ("Amber", "Polymaker", "PLA Basic", 40, 0, 1),
    ]:
        Filament.objects.create(
            type="PLA", color=color, brand=brand, sub_type=sub_type, remaining_percent=remaining, tray_uuid=color,
            is_loaded_in_ams=tray is not None, ams_unit_id=0 if tray is not None else None, current_tray_id=tray,
            last_used=datetime(2026, 1, used, tzinfo=timezone.utc) if used else None)
    return client


def get(client, **params):
    return client.get(reverse("bambu_run:filament_list"), params)


def colors(client, **params) -> list:
    return [spool.color for spool in get(client, **params).context["filaments"]]


@pytest.mark.parametrize("sort,expected", [
    ("color", ["Amber", "Blue", "red"]),
    ("-color", ["red", "Blue", "Amber"]),
    ("brand", ["Blue", "red", "Amber"]),
    ("remaining", ["red", "Amber", "Blue"]),
    ("-remaining", ["Blue", "Amber", "red"]),
    ("location", ["Amber", "Blue", "red"]),
    ("sub_type", ["Amber", "Blue", "red"]),
    ("last_used", ["Amber", "Blue", "red"]),
    ("-last_used", ["Blue", "Amber", "red"]),
])
def test_sort(user_client, sort, expected):
    assert colors(user_client, sort=sort) == expected


@pytest.mark.parametrize("sort", ["sn", "type", "created_by", "-sn", "-location"])
def test_every_column_can_be_sorted(user_client, sort):
    assert len(colors(user_client, sort=sort)) == 3


@pytest.mark.parametrize("bad", ["password", "-", "tray_uuid; DROP", "--color"])
def test_unknown_sort_is_ignored(user_client, bad):
    assert colors(user_client, sort=bad) == colors(user_client)


def test_header_link_flips_the_order_and_keeps_the_filters(user_client):
    assert 'href="?type=PLA&amp;sort=color"' in get(user_client, type="PLA").content.decode()
    page = get(user_client, type="PLA", sort="color", page="1").content.decode()
    assert 'href="?type=PLA&amp;sort=-color"' in page
    assert 'aria-sort="ascending"' in page


def test_filtering_and_paging_keep_the_sort(user_client):
    Filament.objects.bulk_create(Filament(type="PLA", brand="B", color="C") for _ in range(30))
    page = get(user_client, sort="-color").content.decode()
    assert '<input type="hidden" name="sort" value="-color">' in page
    assert "?sort=-color&amp;page=2" in page


def test_stored_spools_come_after_loaded_ones_even_with_an_old_slot(user_client):
    Filament.objects.filter(color="red").update(ams_unit_id=0, current_tray_id=0)
    assert colors(user_client, sort="location") == ["Amber", "Blue", "red"]
    assert colors(user_client, sort="-location") == ["Blue", "Amber", "red"]


def test_last_used_first_by_default(user_client):
    assert colors(user_client) == ["Blue", "Amber", "red"]
    page = get(user_client).content.decode()
    assert 'aria-sort="descending"' in page
    assert 'href="?sort=last_used"' in page
