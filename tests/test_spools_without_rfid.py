"""Spools without a readable RFID tag must stay separate, and must not multiply on every poll."""
import importlib

import pytest
from django.apps import apps

from bambu_run.management.commands.bambu_collector import Command, DeviceSession, resolve_printer_device
from bambu_run.models import Filament

NO_UUID = "0" * 32
NO_TAG = "0" * 16
RED = "FF0000FF"
GREEN = "00FF00FF"


class FakeClient:
    def __init__(self) -> None:
        self.trays: list[dict] = []

    def get_snapshot(self) -> dict:
        return {"gcode_state": "IDLE", "ams_units": [{"unit_id": "0", "ams_type": "AMS"}], "filaments": self.trays}


def tray(tray_id: int, color: str, uuid: str = NO_UUID, remain: int = -1, sub_type: str = "") -> dict:
    return {
        "tray_id": tray_id, "type": "PLA", "sub_type": sub_type, "color": color, "tray_uuid": uuid,
        "tag_uid": NO_TAG if uuid == NO_UUID else uuid[:16], "remain_percent": remain,
        "ams_unit_id": 0, "ams_type": "AMS",
    }


@pytest.fixture
def poll(db):
    """Return a function that makes the collector see the given trays once."""
    printer = resolve_printer_device("SERIAL-A", {"name": "Printer A", "dev_product_name": "P1S"})
    session = DeviceSession(device_id="SERIAL-A", client=FakeClient(), printer=printer)
    command = Command()
    command.verbose = False

    def _poll(*trays: dict) -> None:
        session.client.trays = list(trays)
        command._collect_printer_data(session)

    return _poll


def test_two_spools_without_rfid_are_two_records(poll):
    poll(tray(0, RED), tray(1, GREEN))
    assert Filament.objects.count() == 2


def test_all_zero_ids_are_not_stored(poll):
    poll(tray(0, RED))
    spool = Filament.objects.get()
    assert spool.tray_uuid is None
    assert spool.tag_uid is None


def test_repeated_polls_do_not_create_more_spools(poll):
    for _ in range(3):
        poll(tray(0, RED), tray(1, GREEN))
    assert Filament.objects.count() == 2


def test_two_identical_spools_stay_in_their_own_slots(poll):
    poll(tray(0, RED), tray(1, RED))
    before = dict(Filament.objects.values_list("pk", "current_tray_id"))
    poll(tray(0, RED), tray(1, RED))
    assert dict(Filament.objects.values_list("pk", "current_tray_id")) == before
    assert len(before) == 2


def test_loaded_spool_is_not_swapped_for_an_identical_one_in_storage(poll):
    poll(tray(0, RED))
    loaded = Filament.objects.get()
    Filament.objects.create(type="PLA", brand="eSUN", color="Red", color_hex="#FF0000", remaining_percent=10)
    poll(tray(0, RED))
    loaded.refresh_from_db()
    assert loaded.is_loaded_in_ams


def test_moving_a_spool_to_another_slot_keeps_its_record(poll):
    poll(tray(0, RED))
    poll(tray(1, RED))
    assert Filament.objects.get().current_tray_id == 1


def test_spool_added_by_hand_is_reused_and_keeps_its_remaining_percent(poll):
    mine = Filament.objects.create(type="PLA", brand="eSUN", color="Red", color_hex="#ff0000", remaining_percent=35)
    poll(tray(0, RED, remain=-1))
    mine.refresh_from_db()
    assert Filament.objects.count() == 1
    assert mine.is_loaded_in_ams
    assert mine.remaining_percent == 35


def test_spool_without_rfid_never_takes_over_an_rfid_spool(poll):
    poll(tray(0, RED, uuid="A" * 32, remain=80))
    poll(tray(1, RED))
    assert Filament.objects.count() == 2


def test_migration_clears_all_zero_ids(db):
    spool = Filament.objects.create(type="PLA", brand="X", color="Red", tray_uuid=NO_UUID, tag_uid=NO_TAG)
    real = Filament.objects.create(type="PLA", brand="X", color="Red", tray_uuid="A" * 32, tag_uid="A" * 16)
    migration = importlib.import_module("bambu_run.migrations.0011_clear_blank_rfid")
    migration.clear_blank_rfid(apps, None)
    spool.refresh_from_db()
    real.refresh_from_db()
    assert (spool.tray_uuid, spool.tag_uid) == (None, None)
    assert (real.tray_uuid, real.tag_uid) == ("A" * 32, "A" * 16)
