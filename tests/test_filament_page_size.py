"""How many spools the inventory shows per page, remembered in the browser."""
import pytest
from django.urls import reverse

from bambu_run.models import Filament

URL = "bambu_run:filament_list"


@pytest.fixture
def user_client(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))
    Filament.objects.bulk_create(Filament(type="PLA", brand="Bambu Lab", color=f"C{i}") for i in range(120))
    return client


def shown(client, **params) -> int:
    return len(client.get(reverse(URL), params).context["filaments"])


def test_default_is_20(user_client):
    assert shown(user_client) == 20


@pytest.mark.parametrize("choice,count", [("20", 20), ("50", 50), ("100", 100), ("all", 120)])
def test_choice_is_used_and_remembered(user_client, choice, count):
    assert shown(user_client, per_page=choice) == count
    assert shown(user_client) == count


@pytest.mark.parametrize("bad", ["0", "-5", "abc", "99999", ""])
def test_unknown_choice_is_ignored(user_client, bad):
    shown(user_client, per_page="50")
    assert shown(user_client, per_page=bad) == 50


def test_page_links_keep_the_filters(user_client):
    page = user_client.get(reverse(URL), {"type": "PLA", "search": "C1"}).content.decode()
    assert "?type=PLA&amp;search=C1&amp;page=2" in page


def test_dropdown_is_shown_even_on_one_page(user_client):
    page = user_client.get(reverse(URL), {"per_page": "all"}).content.decode()
    assert '<option value="all" selected>' in page


def test_dropdown_sits_next_to_reset(user_client):
    page = user_client.get(reverse(URL)).content.decode()
    after_reset = page[page.index(">Reset</a>"):]
    assert 'name="per_page"' in after_reset[:after_reset.index("</form>")]


def test_rows_stay_on_one_line(user_client):
    assert '<table class="table table-hover table-sm text-nowrap">' in user_client.get(reverse(URL)).content.decode()
