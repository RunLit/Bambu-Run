"""Sealed boxes: counted per product, and taken off the count when a spool is opened."""
import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from bambu_run import stock
from bambu_run.management.commands.bambu_collector import Command, DeviceSession, resolve_printer_device
from bambu_run.models import Filament, FilamentColor, FilamentStock, StockChange

UUID_A = "A" * 32
UUID_B = "B" * 32
PURPLE_IN_AMS = "7A3E9DFF"


class FakeClient:
    def __init__(self) -> None:
        self.trays: list[dict] = []

    def get_snapshot(self) -> dict:
        return {"gcode_state": "IDLE", "ams_units": [{"unit_id": "0", "ams_type": "AMS"}], "filaments": self.trays}


def tray(uuid=UUID_A, color="000000FF", sub_type="PLA Basic", type="PLA", remain=100, tray_id=0) -> dict:
    return {
        "tray_id": tray_id, "type": type, "sub_type": sub_type, "color": color, "tray_uuid": uuid,
        "tag_uid": uuid[:16], "remain_percent": remain, "ams_unit_id": 0, "ams_type": "AMS",
    }


def make_stock(name="Black", code="000000", sub_type="PLA Basic", type="PLA", brand="Bambu Lab", sealed=3):
    color = FilamentColor.objects.create(
        color_name=name, color_code=code, filament_type=type, filament_sub_type=sub_type, brand=brand)
    return FilamentStock.objects.create(filament_color=color, sealed_count=sealed)


def sealed(item: FilamentStock) -> int:
    item.refresh_from_db()
    return item.sealed_count


@pytest.fixture
def load(db):
    """Return a function that makes the collector see the given trays once."""
    printer = resolve_printer_device("SERIAL-A", {"name": "Printer A", "dev_product_name": "P1S"})
    session = DeviceSession(device_id="SERIAL-A", client=FakeClient(), printer=printer)
    command = Command()
    command.verbose = False

    def _load(*trays: dict) -> None:
        session.client.trays = list(trays)
        command._collect_printer_data(session)

    return _load


@pytest.fixture
def user_client(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))
    return client


# --- A spool is loaded in the AMS ---

def test_new_spool_takes_one_box_off_only_once(load):
    black = make_stock()
    for _ in range(3):
        load(tray())
    assert sealed(black) == 2
    assert StockChange.objects.get().filament.tray_uuid == UUID_A


def test_second_new_spool_takes_another_box(load):
    black = make_stock()
    load(tray(), tray(uuid=UUID_B, tray_id=1))
    assert sealed(black) == 1


def test_only_the_exact_product_changes(load):
    matte = make_stock(name="Charcoal", sub_type="PLA Matte")
    abs_black = make_stock(type="ABS", sub_type="ABS")
    other_brand = make_stock(brand="eSUN")
    load(tray())
    assert [sealed(item) for item in (matte, abs_black, other_brand)] == [3, 3, 3]


def test_product_matches_when_the_printer_names_the_material_differently(load):
    glass = make_stock(type="PA6", sub_type="PA6-GF")
    load(tray(type="PA-GF", sub_type="PA6-GF"))
    assert sealed(glass) == 2


def test_count_never_goes_below_zero(load):
    black = make_stock(sealed=0)
    load(tray())
    assert sealed(black) == 0
    assert not StockChange.objects.exists()


def test_half_used_spool_is_not_a_new_box(load):
    black = make_stock()
    load(tray(remain=55))
    assert sealed(black) == 3


@pytest.mark.parametrize("remain", [-1, 0])
def test_unknown_remaining_counts_as_new(load, remain):
    black = make_stock()
    load(tray(remain=remain))
    assert sealed(black) == 2


def test_spool_without_rfid_never_changes_stock(load):
    black = make_stock()
    load(tray(uuid="0" * 32, remain=100))
    assert sealed(black) == 3


# --- "Is this your ...?" ---

def test_unknown_color_asks_and_yes_corrects_the_color(load, user_client):
    purple = make_stock(name="Purple", code="7B3FA0", sub_type="PLA Silk")
    load(tray(color=PURPLE_IN_AMS, sub_type="PLA Silk"))
    assert sealed(purple) == 3
    question = StockChange.objects.get()
    assert question.status == StockChange.Status.PENDING

    page = user_client.get(reverse("bambu_run:stock_list"))
    assert [option.pk for option in page.context["questions"][0].options] == [purple.pk]

    user_client.post(reverse("bambu_run:stock_answer", args=[question.pk]), {"stock": purple.pk})
    assert sealed(purple) == 2
    assert purple.filament_color.__class__.objects.get(pk=purple.filament_color_id).color_code == "7A3E9D"
    assert Filament.objects.get().color == "Purple"

    load(tray(uuid=UUID_B, color=PURPLE_IN_AMS, sub_type="PLA Silk"))
    assert sealed(purple) == 1


def test_answering_no_changes_nothing(load, user_client):
    purple = make_stock(name="Purple", code="7B3FA0", sub_type="PLA Silk")
    load(tray(color=PURPLE_IN_AMS, sub_type="PLA Silk"))
    user_client.post(reverse("bambu_run:stock_answer", args=[StockChange.objects.get().pk]))
    assert sealed(purple) == 3
    assert user_client.get(reverse("bambu_run:stock_list")).context["questions"] == []


def test_known_color_that_is_not_in_stock_does_not_ask(load):
    make_stock(name="Blue", code="0A2989")
    FilamentColor.objects.create(color_name="Black", color_code="000000", filament_type="PLA",
                                 filament_sub_type="PLA Basic")
    load(tray())
    assert not StockChange.objects.exists()


# --- The page ---

def test_page_needs_login(client, db):
    assert client.get(reverse("bambu_run:stock_list")).status_code == 302


def test_page_shows_sealed_opened_and_total(load, user_client):
    make_stock()
    load(tray())
    Filament.objects.create(brand="Bambu Lab", type="PLA", sub_type="PLA Basic", color="Black",
                            color_hex="#000000", remaining_percent=0)
    product = products(user_client)["Black"]
    assert (product.sealed, product.opened, product.total) == (2, 1, 3)


def products(client) -> dict:
    return {product.color_name: product for product in client.get(reverse("bambu_run:stock_list")).context["products"]}


def make_spool(**fields) -> Filament:
    return Filament.objects.create(**{
        "brand": "Bambu Lab", "type": "ABS", "sub_type": "ABS", "color": "White", "color_hex": "#FFFFFF",
        "remaining_percent": 50, **fields})


def test_page_lists_products_that_only_have_opened_spools(user_client):
    FilamentColor.objects.create(color_name="White", color_code="FFFFFF", filament_type="ABS", filament_sub_type="ABS",
                                 brand="Bambu Lab")
    FilamentColor.objects.create(color_name="Red", color_code="FF0000", filament_type="ABS", brand="Bambu Lab")
    spools = [make_spool(remaining_percent=percent) for percent in (80, 20)]
    listed = products(user_client)
    assert list(listed) == ["White"]  # not the whole color catalogue
    assert (listed["White"].sealed, listed["White"].opened) == (0, 2)
    page = user_client.get(reverse("bambu_run:stock_list")).content.decode()
    assert all(reverse("bambu_run:filament_detail", args=[spool.pk]) in page for spool in spools)


def test_spool_that_is_not_in_the_catalogue_is_listed_too(user_client):
    make_spool(brand="eSUN", color="Moss", color_hex="#445522")
    make_spool(brand="eSUN", color="Moss", color_hex=None)
    assert products(user_client)["Moss"].opened == 2


def test_first_box_can_be_added_straight_from_the_row(user_client):
    """The hidden fields in the row must be enough for the Add Stock address."""
    color = FilamentColor.objects.create(color_name="White", color_code="FFFFFF", filament_type="ABS",
                                         filament_sub_type="ABS", brand="Bambu Lab")
    make_spool()
    make_spool(brand="eSUN", color="Moss", color_hex="#445522")
    listed = products(user_client)
    assert listed["White"].add_fields == {"boxes": 1, "filament_color": color.pk}
    for product in listed.values():
        assert user_client.post(reverse("bambu_run:stock_add"), product.add_fields).status_code == 302
    assert [(p.sealed, p.opened, p.total) for p in products(user_client).values()] == [(1, 1, 2), (1, 1, 2)]


def test_products_are_grouped_by_material(user_client):
    make_stock(name="Black")
    make_stock(name="Ash", sub_type="PLA Matte", code="111111")
    make_stock(name="Amber", code="222222")
    groups = user_client.get(reverse("bambu_run:stock_list")).context["groups"]
    assert [(material, [p.color_name for p in items]) for material, items in groups] == [
        ("PLA Basic", ["Amber", "Black"]), ("PLA Matte", ["Ash"])]


def test_filament_page_links_to_stock(user_client):
    assert reverse("bambu_run:stock_list") in user_client.get(reverse("bambu_run:filament_list")).content.decode()


def test_filament_page_works_when_stock_is_not_wired_up(user_client, settings):
    settings.ROOT_URLCONF = "tests.urls_without_stock"
    assert user_client.get("/filaments/").status_code == 200


def test_read_only_page_has_no_change_buttons(rf, django_user_model, db):
    from bambu_run.views import StockListView

    class ReadOnlyView(StockListView):
        def can_edit_stock(self) -> bool:
            return False

    make_stock(brand="eSUN")
    request = rf.get("/")
    request.user = django_user_model.objects.create_user(username="viewer", password="pw")
    html = ReadOnlyView.as_view()(request).render().content.decode()
    assert "Black" in html
    assert "<form" not in html


# --- Changing stock by hand ---

def add(client, **data):
    return client.post(reverse("bambu_run:stock_add"), {"boxes": 4, **data})


NEW_PURPLE = {"brand": "eSUN", "type": "PLA", "sub_type": "PLA Silk", "color_name": "Purple", "color_hex": "#7B3FA0"}


def test_add_boxes_for_a_catalogue_color(user_client):
    color = FilamentColor.objects.create(color_name="Black", color_code="000000", filament_type="PLA",
                                         filament_sub_type="PLA Basic")
    add(user_client, filament_color=color.pk)
    add(user_client, filament_color=color.pk)
    assert FilamentStock.objects.get().sealed_count == 8


def test_create_a_product_while_adding(user_client):
    add(user_client, **NEW_PURPLE)
    color = FilamentStock.objects.get(sealed_count=4).filament_color
    assert (color.color_name, color.color_code, color.brand) == ("Purple", "7B3FA0", "eSUN")
    assert color.filament_type_fk.sub_type == "PLA Silk"


def test_creating_an_existing_product_adds_to_it(user_client):
    add(user_client, **NEW_PURPLE)
    add(user_client, **{**NEW_PURPLE, "color_name": "purple", "brand": "esun", "color_hex": "#112233"})
    assert FilamentStock.objects.get().sealed_count == 8


def test_two_names_for_one_color_code_is_an_error(user_client):
    add(user_client, **NEW_PURPLE)
    response = add(user_client, **{**NEW_PURPLE, "color_name": "Violet"})
    assert response.status_code == 400
    assert "Purple" in response.json()["errors"]["color_hex"][0]
    assert FilamentStock.objects.get().sealed_count == 4


@pytest.mark.parametrize("bad", [{"boxes": 0}, {"boxes": "x"}, {"color_hex": "red"}, {"type": ""}, {"color_name": " "}])
def test_bad_input_is_rejected(user_client, bad):
    assert add(user_client, **{**NEW_PURPLE, **bad}).status_code == 400
    assert not FilamentStock.objects.exists()


def test_plus_and_minus(user_client):
    black = make_stock(sealed=1)
    url = reverse("bambu_run:stock_adjust", args=[black.pk])
    user_client.post(url, {"change": 1})
    assert sealed(black) == 2
    for _ in range(4):
        user_client.post(url, {"change": -1})
    assert sealed(black) == 0


def test_adjust_ignores_anything_but_one(user_client):
    black = make_stock()
    assert user_client.post(reverse("bambu_run:stock_adjust", args=[black.pk]), {"change": 50}).status_code == 400
    assert sealed(black) == 3


def test_i_opened_one_and_undo(user_client):
    red = make_stock(name="Red", code="FF0000", brand="eSUN")
    user_client.post(reverse("bambu_run:stock_open", args=[red.pk]))
    spool = Filament.objects.get()
    assert sealed(red) == 2
    assert (spool.brand, spool.color, spool.color_hex, spool.remaining_percent) == ("eSUN", "Red", "#FF0000", 100)

    undo = reverse("bambu_run:stock_undo", args=[StockChange.objects.get().pk])
    user_client.post(undo)
    user_client.post(undo)
    assert sealed(red) == 3
    assert not Filament.objects.exists()


def test_undo_keeps_a_spool_that_was_used_since(load, user_client):
    red = make_stock(name="Red", code="FF0000", brand="eSUN")
    user_client.post(reverse("bambu_run:stock_open", args=[red.pk]))
    load(tray(uuid="0" * 32, color="FF0000FF"))
    user_client.post(reverse("bambu_run:stock_undo", args=[StockChange.objects.get().pk]))
    assert sealed(red) == 3
    assert Filament.objects.count() == 1


def test_undo_after_automatic_change_keeps_the_spool(load, user_client):
    black = make_stock()
    load(tray())
    user_client.post(reverse("bambu_run:stock_undo", args=[StockChange.objects.get().pk]))
    assert sealed(black) == 3
    assert Filament.objects.count() == 1


def test_opening_with_nothing_sealed_does_nothing(user_client):
    red = make_stock(sealed=0, brand="eSUN")
    user_client.post(reverse("bambu_run:stock_open", args=[red.pk]))
    assert not Filament.objects.exists()


@pytest.mark.parametrize("name", ["stock_adjust", "stock_open", "stock_undo", "stock_answer"])
def test_changes_need_post_and_login(client, user_client, name):
    url = reverse(f"bambu_run:{name}", args=[1])
    assert user_client.get(url).status_code == 405
    user_client.logout()
    assert client.post(url).status_code == 302


def test_color_with_stock_cannot_be_deleted(user_client):
    black = make_stock()
    response = user_client.post(reverse("bambu_run:filament_color_delete", args=[black.filament_color_id]))
    assert response.status_code == 200
    assert "stock" in response.content.decode().lower()
    assert FilamentColor.objects.exists()


def test_database_refuses_a_negative_count(db):
    with pytest.raises(IntegrityError), transaction.atomic():
        make_stock(sealed=-1)


def test_picker_offers_catalogue_and_opened_spools(db):
    make_stock()
    Filament.objects.create(brand="eSUN", type="PETG", color="Red", color_hex="#C62828")
    options = stock.product_options()
    assert [(o["name"], o["id"] is None) for o in options] == [("Black PLA Basic", False), ("Red PETG (eSUN)", True)]


def test_undo_asks_before_it_submits(user_client):
    stock.change_sealed(make_stock().pk, 1, StockChange.Reason.MANUAL)
    page = user_client.get(reverse("bambu_run:stock_list")).content.decode()
    assert '<button type="button" class="btn btn-sm btn-outline-secondary" data-ask>Undo</button>' in page
    assert '<span data-ask-confirm hidden>' in page
    assert 'Yes, undo</button>' in page
