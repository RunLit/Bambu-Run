"""The shipped Bambu Lab color catalogue, and how spools get their color name from it."""
from pathlib import Path

import pytest
from django.core.management import call_command
from django.urls import reverse

from bambu_run.models import Filament, FilamentColor, FilamentStock
from bambu_run.stock import add_boxes, list_products, product_options, take_box_for_new_spool
from bambu_run.utils import match_filament_color

CATALOG = Path(__file__).parent.parent / "docs" / "Bambu_Color_Catalog"


@pytest.fixture
def catalog(db):
    call_command("bambu_import_colors", str(CATALOG), verbosity=0)


def make_color(name, code, sub_type, type="PLA", **kwargs):
    return FilamentColor.objects.create(
        color_name=name, color_code=code, filament_type=type, filament_sub_type=sub_type, **kwargs)


@pytest.mark.parametrize("type,sub_type,code,name", [
    ("ABS", "ABS", "DFD1A7", "Beige"),
    ("ABS-GF", "ABS-GF", "C6C6C6", "Gray"),
    ("ABS-S", "Support for ABS", "FFFFFF", "White"),
    ("PLA", "PLA Silk+", "F4A925", "Gold"),
    ("PLA", "PLA Marble", "F7F3F0", "White Marble"),
    ("PLA", "PLA Glow", "FF9D5B", "Glow Orange"),
    ("PLA", "PLA Basic", "FFFFFF", "Jade White"),
    ("PLA", "PLA Matte", "FFFFFF", "Ivory White"),
    ("PA-GF", "PA6-GF", "75AED8", "Blue"),
    ("ASA-AERO", "ASA-Aero", "F5F1DD", "White"),
    ("PLA-S", "Support for PLA/PETG", "000000", "Black"),
    # Real tags whose color differs from Bambu Lab's own list
    ("PLA", "PLA Wood", "3F231C", "Rosewood"),
    ("ABS", "ABS", "FFB81C", "Yellow"),
    ("ASA", "ASA", "FFFFFF", "White"),
    ("PA-S", "Support For PA", "C0DF16", "Green"),
])
def test_catalog_names_what_the_printer_reports(catalog, type, sub_type, code, name):
    assert match_filament_color(type, sub_type, code).color_name == name


def test_clear_and_black_are_different_colors(catalog):
    assert match_filament_color("PC", "PC", "000000").color_name == "Black"
    assert match_filament_color("PC", "PC", "000000", is_transparent=True).color_name == "Transparent"


def test_clear_spool_does_not_take_a_black_box(catalog):
    black = FilamentStock.objects.create(
        filament_color=FilamentColor.objects.get(color_name="Black", filament_sub_type="PC"), sealed_count=2)
    take_box_for_new_spool(Filament.objects.create(
        type="PC", sub_type="PC", brand="Bambu Lab", color_hex="#000000", is_transparent=True, remaining_percent=100))
    black.refresh_from_db()
    assert black.sealed_count == 2


def test_another_material_never_lends_its_color_name(db):
    make_color("Ivory White", "FFFFFF", "PLA Matte")
    assert match_filament_color("PLA", "PLA Basic", "FFFFFF") is None
    assert match_filament_color("PLA", "", "FFFFFF").color_name == "Ivory White"


def test_silk_and_silk_plus_stay_apart(db):
    make_color("White", "FFFFFF", "PLA Silk")
    assert match_filament_color("PLA", "PLA Silk+", "FFFFFF") is None


def test_importing_again_adds_nothing(catalog, capsys):
    count = FilamentColor.objects.count()
    call_command("bambu_import_colors", str(CATALOG))
    assert FilamentColor.objects.count() == count
    assert "ERROR" not in capsys.readouterr().err


def test_import_keeps_colors_saved_under_another_type_or_name(db):
    make_color("My Blue", "75AED8", "PA6-GF", type="PA6")
    call_command("bambu_import_colors", str(CATALOG), verbosity=0)
    assert FilamentColor.objects.get(color_code="75AED8").color_name == "My Blue"


def test_import_names_the_spools_you_already_have(db):
    make_color("Ivory White", "FFFFFF", "PLA Matte")

    def spool(color, color_hex, sub_type, type="PLA", created_by="Auto Detection"):
        return Filament.objects.create(
            type=type, sub_type=sub_type, brand="Bambu Lab", color=color, color_hex=color_hex, created_by=created_by)

    unnamed = spool("#C6C6C6", "#C6C6C6", "ABS-GF", type="ABS-GF")
    borrowed = spool("Ivory White", "#FFFFFF", "PLA Basic")
    renamed_by_user = spool("Workshop white", "#FFFFFF", "PLA Basic")
    typed_by_user = spool("Ivory White", "#FFFFFF", "PLA Basic", created_by="Manual")
    call_command("bambu_import_colors", str(CATALOG), verbosity=0)

    spools = (unnamed, borrowed, renamed_by_user, typed_by_user)
    for item in spools:
        item.refresh_from_db()
    assert [item.color for item in spools] == ["Gray", "Jade White", "Workshop white", "Ivory White"]


def test_dry_run_writes_nothing(db):
    spool = Filament.objects.create(type="ABS", sub_type="ABS", color="#DFD1A7", color_hex="#DFD1A7")
    call_command("bambu_import_colors", str(CATALOG), dry_run=True, verbosity=0)
    spool.refresh_from_db()
    assert not FilamentColor.objects.exists()
    assert spool.color == "#DFD1A7"


def test_adding_an_existing_color_by_hand_shows_an_error(client, django_user_model, catalog):
    client.force_login(django_user_model.objects.create_user(username="tester", password="pw"))
    beige = FilamentColor.objects.get(color_name="Beige", filament_sub_type="ABS")
    response = client.post(reverse("bambu_run:filament_color_create"), {
        "color_name": "Beige", "color_hex_input": "#DFD1A7", "filament_type_fk": beige.filament_type_fk_id})
    assert response.status_code == 200
    assert "already exists" in response.content.decode()


def test_a_color_with_two_codes_is_one_product(catalog):
    codes = FilamentColor.objects.filter(color_name="Rosewood")
    listed = codes.get(color_code="4C241C")
    assert codes.count() == 2
    assert [option["name"] for option in product_options()].count("Rosewood PLA Wood") == 1

    boxes = FilamentStock.objects.create(filament_color=listed, sealed_count=2)
    take_box_for_new_spool(Filament.objects.create(
        type="PLA", sub_type="PLA Wood", brand="Bambu Lab", color="Rosewood", color_hex="#3F231C",
        remaining_percent=100))
    boxes.refresh_from_db()
    assert boxes.sealed_count == 1
    assert [(product.sealed, product.opened) for product in list_products()] == [(1, 1)]


def test_adding_the_other_code_adds_to_the_same_boxes(catalog):
    for color in FilamentColor.objects.filter(color_name="Rosewood"):
        add_boxes(color, 2)
    assert FilamentStock.objects.get().sealed_count == 4
