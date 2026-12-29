"""
Sealed filament boxes: how many are on the shelf, and what changes the count.

A product is a ``FilamentColor`` (brand + material + color). Sealed boxes of one product are identical, so they
are a plain number. Once a box is opened it becomes a ``Filament`` spool of its own.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from django.db import transaction

from .conf import app_settings
from .models import Filament, FilamentColor, FilamentStock, StockChange
from .utils import match_and_update_filament_color, material_key, strip_color_padding

#: A spool first seen below this was opened before, so it did not come out of a sealed box.
NEW_SPOOL_MIN_PERCENT = 90
FULL_PERCENT = 100

ProductKey = Tuple[str, str, str, bool]
#: Brand, material, color name, and whether it is transparent
ProductID = Tuple[str, str, str, bool]


def product_key(
    brand: str, type: str, sub_type: Optional[str], color_hex: Optional[str], is_transparent: bool = False
) -> ProductKey:
    """
    Identify a product, however its brand, material and color were written.

    Clear and black share the color code 000000, so transparency is part of the key.
    """
    return brand.lower(), material_key(type, sub_type), (color_hex or "").lstrip("#").upper(), is_transparent


def color_key(color: FilamentColor) -> ProductKey:
    return product_key(color.brand, color.filament_type, color.filament_sub_type, color.color_code, color.is_transparent)


def spool_key(spool: Filament) -> ProductKey:
    return product_key(spool.brand, spool.type, spool.sub_type, spool.color_hex, spool.is_transparent)


def product_name(color_name: str, type: str, sub_type: Optional[str], brand: str) -> str:
    """Return e.g. "Black PLA Basic", with the brand added when it is not the default one."""
    suffix = "" if is_automatic(brand) else f" ({brand})"
    return f"{color_name} {sub_type or type}{suffix}"


def color_product_name(color: FilamentColor) -> str:
    return product_name(color.color_name, color.filament_type, color.filament_sub_type, color.brand)


def is_automatic(brand: str) -> bool:
    """Whether the AMS can tell when a spool of this brand is new."""
    return brand.lower() == app_settings.AUTO_CREATE_BRAND.lower()


def same_product(color: FilamentColor) -> List[FilamentColor]:
    """
    Return a color with its other codes, the color itself first.

    Some RFID tags carry another code than Bambu Lab's own list: Rosewood is 4C241C there, 3F231C on the tag.
    """
    others = FilamentColor.objects.filter(brand=color.brand, color_name__iexact=color.color_name).exclude(pk=color.pk)
    return [color] + [other for other in others if _product_id(other) == _product_id(color)]


def _product_id(color: FilamentColor) -> ProductID:
    return _make_id(color.brand, color.filament_type, color.filament_sub_type, color.color_name, color.is_transparent)


def _make_id(brand: str, type: str, sub_type: Optional[str], color_name: str, is_transparent: bool) -> ProductID:
    return brand.lower(), material_key(type, sub_type), color_name.lower(), is_transparent


@dataclass
class Product:
    """One brand, material and color: the sealed boxes on the shelf and the spools that are open"""

    brand: str
    type: str
    sub_type: Optional[str]
    color_name: str
    hex: Optional[str]
    is_transparent: bool
    color: Optional[FilamentColor] = None
    stock: Optional[FilamentStock] = None
    spools: List[Filament] = field(default_factory=list)

    @property
    def key(self) -> str:
        """Name this product in a form. It stays the same when the product gets its first box."""
        *names, is_transparent = _make_id(
            self.brand, self.type, self.sub_type, self.color_name, self.is_transparent)
        return "|".join([*names, "clear" if is_transparent else ""])

    @property
    def can_be_stocked(self) -> bool:
        """Whether there is enough to put a box on the shelf: a new product needs a color code."""
        return bool(self.stock or self.color or self.hex)

    @property
    def material(self) -> str:
        return self.sub_type or self.type

    @property
    def name(self) -> str:
        return product_name(self.color_name, self.type, self.sub_type, self.brand)

    @property
    def is_automatic(self) -> bool:
        return is_automatic(self.brand)

    @property
    def sealed(self) -> int:
        return self.stock.sealed_count if self.stock else 0

    @property
    def opened(self) -> int:
        return len(self.spools)

    @property
    def total(self) -> int:
        return self.sealed + self.opened

    @property
    def is_running_out(self) -> bool:
        """Whether no box is left and the opened spools together are low. Unknown amounts don't count as low."""
        left = [spool.percent_left for spool in self.spools]
        return not self.sealed and None not in left and sum(left) < Filament.LOW_PERCENT

    @property
    def add_fields(self) -> Dict[str, Any]:
        """What the Add Stock form needs to know about this product, apart from the number of boxes."""
        if self.color:
            return {"filament_color": self.color.pk}
        return {
            "brand": self.brand, "type": self.type, "sub_type": self.sub_type or "",
            "color_name": self.color_name, "color_hex": self.hex or "",
        }


def list_products() -> List[Product]:
    """
    List every product the user owns, by material and color: with boxes in stock, with opened spools, or both.

    Empty and depleted spools are left out. A product that ran out stays as long as it is in stock with 0 boxes.
    """
    colors = {color_key(color): color for color in FilamentColor.objects.all()}
    products: Dict[str, Product] = {}
    for stock in FilamentStock.objects.select_related("filament_color"):
        product = product_of_color(stock.filament_color)
        product.stock = stock
        products[product.key] = product

    open_spools = Filament.objects.filter(depleted_at=None)
    for spool in open_spools.order_by("remaining_percent", "pk"):
        if spool.percent_left == 0:
            continue
        of_spool = product_of_spool(spool, colors.get(spool_key(spool)))
        product = products.setdefault(of_spool.key, of_spool)
        product.hex = product.hex or spool.color_hex
        product.spools.append(spool)

    return sorted(products.values(), key=lambda product: (
        product.material.lower(), product.color_name.lower(), product.brand.lower()))


def product_of_color(color: FilamentColor) -> Product:
    return Product(
        color.brand, color.filament_type, color.filament_sub_type, color.color_name, color.get_hex_color(),
        color.is_transparent, color)


def product_of_spool(spool: Filament, color: Optional[FilamentColor] = None) -> Product:
    """Name the product of a spool: by its color in the catalogue, or else as it is written on the spool."""
    if color:
        return product_of_color(color)
    return Product(spool.brand, spool.type, spool.sub_type, spool.color, spool.color_hex, spool.is_transparent)


@transaction.atomic
def change_sealed(
    stock_id: int, change: int, reason: str, spool: Optional[Filament] = None
) -> Optional[StockChange]:
    """
    Change a sealed count and log it. The count stops at zero.

    :return: the logged change, or None when the count stayed the same
    """
    stock = FilamentStock.objects.select_for_update().get(pk=stock_id)
    new_count = max(0, stock.sealed_count + change)
    actual_change = new_count - stock.sealed_count
    if not actual_change:
        return None

    stock.sealed_count = new_count
    stock.save()
    return StockChange.objects.create(stock=stock, change=actual_change, reason=reason, filament=spool)


def add_boxes(color: FilamentColor, boxes: int) -> None:
    """Put sealed boxes of a product on the shelf."""
    stock = FilamentStock.objects.filter(filament_color__in=same_product(color)).first()
    if not stock:
        stock = FilamentStock.objects.create(filament_color=color)
    change_sealed(stock.pk, boxes, StockChange.Reason.ADDED)


def take_box_for_new_spool(spool: Filament) -> None:
    """
    Take a box off the shelf for a spool the AMS has just seen for the first time.

    When the color is unknown, but something similar is in stock, the Stock page asks the user instead.
    """
    if 0 < spool.remaining_percent < NEW_SPOOL_MIN_PERCENT:
        return

    key = spool_key(spool)
    color = next((color for color in FilamentColor.objects.all() if color_key(color) == key), None)
    if color:
        stock = FilamentStock.objects.filter(filament_color__in=same_product(color)).first()
        if stock:
            change_sealed(stock.pk, -1, StockChange.Reason.AMS, spool)
    elif similar_stock(spool):
        StockChange.objects.create(reason=StockChange.Reason.AMS, status=StockChange.Status.PENDING, filament=spool)


def similar_stock(spool: Filament) -> List[FilamentStock]:
    """Return sealed products of the same brand and material as a spool, whatever their color."""
    in_stock = FilamentStock.objects.filter(sealed_count__gt=0).select_related("filament_color")
    material = spool_key(spool)[:2]
    return [stock for stock in in_stock if color_key(stock.filament_color)[:2] == material]


@transaction.atomic
def answer_question(question_id: int, stock_id: Optional[int]) -> None:
    """
    Settle an "Is this your ...?" question.

    :param question_id: the pending change
    :param stock_id: the product the spool came from, or None if it was none of them
    """
    question = StockChange.objects.select_for_update().filter(
        pk=question_id, status=StockChange.Status.PENDING, filament__isnull=False,
    ).first()
    if not question:
        return
    if stock_id is None:
        question.status = StockChange.Status.DISMISSED
        question.save()
        return

    spool = question.filament
    stock = next((option for option in similar_stock(spool) if option.pk == stock_id), None)
    if not stock:
        return

    # The printer knows the exact color, so the next spool of this product is recognised by itself.
    color = stock.filament_color
    color.color_code = strip_color_padding(spool.color_hex.lstrip("#"))
    color.is_transparent = spool.is_transparent
    if not any(color_key(other) == color_key(color) for other in FilamentColor.objects.exclude(pk=color.pk)):
        color.save()
        match_and_update_filament_color(color)

    question.delete()
    change_sealed(stock.pk, -1, StockChange.Reason.AMS, spool)


@transaction.atomic
def open_box(stock_id: int) -> None:
    """Open a box by hand, for spools the AMS cannot recognise."""
    change = change_sealed(stock_id, -1, StockChange.Reason.OPENED)
    if not change:
        return

    color = change.stock.filament_color
    change.filament = Filament.objects.create(
        filament_type=color.filament_type_fk, type=color.filament_type, sub_type=color.filament_sub_type,
        brand=color.brand, color=color.color_name, color_hex=color.get_hex_color(),
        is_transparent=color.is_transparent, remaining_percent=FULL_PERCENT, created_by="Manual",
    )
    change.save()


@transaction.atomic
def undo_change(change_id: int) -> None:
    """Reverse a change once. A spool created by "I opened one" goes too, unless it has been used since."""
    change = StockChange.objects.select_for_update().filter(
        pk=change_id, status=StockChange.Status.APPLIED, stock__isnull=False,
    ).first()
    if not change:
        return

    stock = FilamentStock.objects.select_for_update().get(pk=change.stock_id)
    stock.sealed_count = max(0, stock.sealed_count - change.change)
    stock.save()
    change.status = StockChange.Status.UNDONE
    change.save()

    spool = change.filament
    if change.reason == StockChange.Reason.OPENED and spool:
        if not (spool.usage_snapshots.exists() or spool.print_usages.exists()):
            spool.delete()


def product_options() -> List[Dict[str, Any]]:
    """List every product the user can pick: the color catalogue, then opened spools that are not in it."""
    sealed = dict(FilamentStock.objects.values_list("filament_color_id", "sealed_count"))
    colors = list(FilamentColor.objects.all())
    products: Dict[ProductID, FilamentColor] = {}
    for color in colors:
        product_id = _product_id(color)
        if product_id not in products or color.pk in sealed:
            products[product_id] = color
    options = [
        {"id": color.pk, "name": color_product_name(color), "hex": color.get_hex_color(),
         "sealed": sealed.get(color.pk)}
        for color in products.values()
    ]

    known = {color_key(color) for color in colors}
    for spool in Filament.objects.exclude(color_hex__isnull=True).exclude(color_hex=""):
        if spool_key(spool) in known:
            continue
        known.add(spool_key(spool))
        options.append({
            "id": None, "name": product_name(spool.color, spool.type, spool.sub_type, spool.brand),
            "hex": spool.color_hex, "sealed": None, "brand": spool.brand, "type": spool.type,
            "sub_type": spool.sub_type or "", "color_name": spool.color,
        })
    return options
