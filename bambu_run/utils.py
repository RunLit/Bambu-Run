"""
Utility functions for filament color matching
"""

import re
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from .models import FilamentColor

#: ``Filament.created_by`` of spools added by the collector.
AUTO_CREATED_BY = 'Auto Detection'

# BambuLab AMS reports colors as 8-char hex with an alpha channel suffix (e.g. '489FDFFF').
# Opaque filaments use alpha 'FF'. Clear/transparent filaments use alpha '00' (e.g. '00000000').
MQTT_COLOR_HEX_LENGTH = 6


def clean_rfid(value: Optional[str]) -> Optional[str]:
    """
    Return an RFID identifier from MQTT, or None when the printer reports no tag.

    A spool without a readable tag is reported as an empty or all-zero ID, which must never be
    treated as a real one: every such spool would look like the same spool.
    """
    return value if value and value.strip("0") else None


def is_mqtt_color_transparent(mqtt_color):
    """
    Return True if the AMS color represents a clear/transparent filament.
    Bambu Lab uses alpha=00 for transparent (e.g. '00000000'), not 'FF' like opaque filaments.
    """
    return bool(mqtt_color) and len(mqtt_color) == 8 and mqtt_color[6:8].upper() == '00'


def strip_color_padding(mqtt_color):
    """
    Strip alpha padding from MQTT color, returning the 6-char RGB hex.
    MQTT: '000000FF' -> '000000'  (opaque black)
    MQTT: '00000000' -> '000000'  (transparent — use is_mqtt_color_transparent() to distinguish)
    MQTT: 'FF6A13FF' -> 'FF6A13'
    """
    if not mqtt_color:
        return None
    if len(mqtt_color) == 8:
        return mqtt_color[:MQTT_COLOR_HEX_LENGTH].upper()
    return mqtt_color[:MQTT_COLOR_HEX_LENGTH].upper() if len(mqtt_color) >= MQTT_COLOR_HEX_LENGTH else mqtt_color.upper()


def material_key(type: str, sub_type: Optional[str]) -> str:
    """
    Identify a material however it was written: "ASA-Aero" and "ASA Aero" are the same.

    The sub type already names the material, and the printer's type can differ from the catalogue's
    ("PA-GF" and "PA6" for "PA6-GF"), so the type only counts when there is no sub type.
    """
    return re.sub(r"[^a-z0-9+]", "", (sub_type or type).lower())


def match_filament_color(
    filament_type: str, filament_sub_type: Optional[str], color_code: Optional[str], brand: str = 'Bambu Lab',
    is_transparent: bool = False,
) -> Optional["FilamentColor"]:
    """
    Find the catalogue color of a spool.

    A color of another material is never used: white is "Jade White" in PLA Basic, but "Ivory White" in PLA Matte.

    :return: the color, or None when the catalogue doesn't have it
    """
    from .models import FilamentColor

    if not all([filament_type, color_code]):
        return None

    same_color = list(FilamentColor.objects.filter(
        color_code__iexact=color_code, brand=brand, is_transparent=is_transparent))
    same_type = [color for color in same_color if color.filament_type == filament_type]
    if not filament_sub_type:
        return next(iter(same_type), None)

    material = material_key(filament_type, filament_sub_type)
    exact = [color for color in same_color if material_key(color.filament_type, color.filament_sub_type) == material]
    any_sub_type = [color for color in same_type if not color.filament_sub_type]
    return next(iter(exact + any_sub_type), None)


def match_and_update_filament_color(filament_color: "FilamentColor") -> int:
    """
    Give every spool of this color its name.

    :return: number of spools updated
    """
    from .models import Filament

    same_color = Filament.objects.filter(
        brand=filament_color.brand, color_hex__iexact=filament_color.get_hex_color(),
        is_transparent=filament_color.is_transparent)
    if filament_color.filament_sub_type:
        material = material_key(filament_color.filament_type, filament_color.filament_sub_type)
        matching = [spool.pk for spool in same_color if material_key(spool.type, spool.sub_type) == material]
        same_color = Filament.objects.filter(pk__in=matching)
    else:
        same_color = same_color.filter(type=filament_color.filament_type)
    return same_color.update(color=filament_color.color_name)


def name_spools_from_catalog(brand: str) -> int:
    """
    Name the spools that never got a proper color name.

    Only names the app chose itself are replaced: a hex code, or the name of another material's color
    on a spool the AMS added. Names typed by the user stay.

    :return: number of spools renamed
    """
    from .models import Filament, FilamentColor

    renamed = 0
    for spool in Filament.objects.filter(brand=brand).exclude(color_hex__isnull=True).exclude(color_hex=''):
        code = spool.color_hex.lstrip('#')
        color = match_filament_color(spool.type, spool.sub_type, code, brand, spool.is_transparent)
        if not color or color.color_name == spool.color:
            continue
        is_hex_name = spool.color.lstrip('#').upper() == code.upper()
        is_borrowed_name = spool.created_by == AUTO_CREATED_BY and FilamentColor.objects.filter(
            brand=brand, color_code__iexact=code, color_name=spool.color).exists()
        if is_hex_name or is_borrowed_name:
            spool.color = color.color_name
            spool.save(update_fields=['color', 'updated_at'])
            renamed += 1
    return renamed
