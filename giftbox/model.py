"""编校用的领域对象。

资料里的说法先保留成 :class:`Claim`（对象、范围、方面、状态、来源），
再按具体配法汇总；草案和渠道回执引用同一套状态名。
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

# 面向读者的四种结论。
CONTAINS = "明确含有"
CONTACT = "可能接触"
EXCLUDED = "明确排除"
INSUFFICIENT = "证据不够"
# 生产接触面单独一档，免得把“不接触”读成“配料里不含”。
NO_CONTACT = "不接触"
UNKNOWN_PRODUCTION = "接触情况无资料"

# 声明内部状态，比读者结论更细：配料成分与生产接触分开记。
ST_CONTAINS = "contains"
ST_EXCLUDED = "excluded"
ST_CONTACT = "contact"
ST_NO_CONTACT = "no_contact"
ST_UNKNOWN = "unknown"

ASPECT_INGREDIENT = "ingredient"
ASPECT_PRODUCTION = "production"
ASPECT_NAMES = {ASPECT_INGREDIENT: "配料", ASPECT_PRODUCTION: "生产接触"}
LAYER_NAMES = {"short": "短说明", "detail": "明细"}

CLASS_NUT = "坚果"

STATUS_RANK = {CONTAINS: 4, CONTACT: 3, INSUFFICIENT: 2, EXCLUDED: 1}
PRODUCTION_RANK = {ST_CONTACT: 3, ST_UNKNOWN: 2, ST_NO_CONTACT: 1}

def ingredient_label(status: str) -> str:
    if status == ST_CONTAINS:
        return CONTAINS
    if status == ST_EXCLUDED:
        return EXCLUDED
    return INSUFFICIENT


def production_label(status: str) -> str:
    if status == ST_CONTACT:
        return CONTACT
    if status == ST_NO_CONTACT:
        return NO_CONTACT
    return UNKNOWN_PRODUCTION


def overall_label(ingredient: str, production: str) -> str:
    if ingredient == ST_CONTAINS:
        return CONTAINS
    if production == ST_CONTACT:
        return CONTACT
    if ingredient == ST_EXCLUDED and production == ST_NO_CONTACT:
        return EXCLUDED
    return INSUFFICIENT


def worst(statuses: list[str]) -> str:
    """合并同一物质在多个配料上的结论，取最保守的一档。"""
    if not statuses:
        return INSUFFICIENT
    return max(statuses, key=lambda item: STATUS_RANK[item])


def worst_production(statuses: list[str]) -> str:
    """未知（接触情况无资料）要压过“不接触”，但“可能接触”仍最重。"""
    if not statuses:
        return UNKNOWN_PRODUCTION
    return max(statuses, key=lambda item: PRODUCTION_RANK[item])


@dataclasses.dataclass(frozen=True)
class Claim:
    """一段文书里可落地的一条声明。

    ``type`` 为 None 表示覆盖整份配料（所有型号）；``substance`` 可以是
    具体物质或类别名（如“坚果”），类别声明在抽取时已落到 ``RULE`` 列举的
    每种物质，``detail`` 保留它原本是逐条列举还是类别概括。
    """

    source: str
    supplier: str
    item: str
    type: str | None
    aspect: str
    substance: str
    status: str
    effective: dt.date
    detail: str = "specific"      # specific / class
    qualifier: str | None = None
    replaces: tuple[str, ...] = ()
    replaced_aspects: frozenset[str] = frozenset()

    @property
    def key(self) -> tuple[str, str, str | None, str, str]:
        return (self.supplier, self.item, self.type, self.aspect, self.substance)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "supplier": self.supplier,
            "item": self.item,
            "type": self.type,
            "aspect": self.aspect,
            "substance": self.substance,
            "status": self.status,
            "effective": self.effective.isoformat(),
            "detail": self.detail,
            "qualifier": self.qualifier,
            "replaces": list(self.replaces),
        }


@dataclasses.dataclass(frozen=True)
class Dispute:
    """尚未解决、不能用来替商家下绝对结论的异议。"""

    source: str
    supplier: str
    item: str
    type: str | None
    substance: str
    status: str
    effective: dt.date
    reasons: tuple[str, ...]
    targets: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "supplier": self.supplier,
            "item": self.item,
            "type": self.type,
            "substance": self.substance,
            "claimed": self.status,
            "effective": self.effective.isoformat(),
            "reasons": list(self.reasons),
            "targets": list(self.targets),
        }


@dataclasses.dataclass(frozen=True)
class Part:
    item: str
    type: str | None = None
    supplier: str | None = None
    # 配方只写品名而没有原料号时，可能对应的（供应商, 原料号）。多于一条即须先
    # 确定实际所用文书，不能按名称共用。
    candidates: tuple[tuple[str, str], ...] = ()

    @property
    def spec(self) -> str:
        base = f"{self.item}:{self.type}" if self.type else self.item
        return f"{self.supplier}/{base}" if self.supplier else base

    @property
    def resolved(self) -> bool:
        return not self.candidates or len(self.candidates) == 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "item": self.item, "type": self.type, "supplier": self.supplier,
            "spec": self.spec, "candidates": [list(pair) for pair in self.candidates],
        }


@dataclasses.dataclass
class Combo:
    id: str
    name: str
    page: str
    parts: list[Part]
    refs: tuple[str, ...]
    body: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "page": self.page,
            "parts": [part.as_dict() for part in self.parts], "refs": list(self.refs),
        }


@dataclasses.dataclass(frozen=True)
class PartStatus:
    part: Part
    ingredient: str
    production: str
    status: str
    claims: tuple[Claim, ...]
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "part": self.part.as_dict(),
            "ingredient": ingredient_label(self.ingredient),
            "production": production_label(self.production),
            "status": self.status,
            "evidence": [claim.as_dict() for claim in self.claims],
            "notes": list(self.notes),
        }


@dataclasses.dataclass(frozen=True)
class SubstanceStatus:
    substance: str
    status: str
    ingredient: str
    production: str
    parts: tuple[PartStatus, ...]
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "ingredient": ingredient_label(self.ingredient),
            "production": production_label(self.production),
            "parts": [part.as_dict() for part in self.parts],
            "evidence_sources": sorted({claim.source for part in self.parts for claim in part.claims}),
            "notes": list(self.notes),
        }


@dataclasses.dataclass
class ComboStatus:
    combo: Combo
    substances: dict[str, SubstanceStatus]
    disputes: tuple[Dispute, ...]
    notes: tuple[str, ...] = ()

    @property
    def has_dispute(self) -> bool:
        return bool(self.disputes)

    def status(self, substance: str) -> str:
        row = self.substances.get(substance)
        return row.status if row else INSUFFICIENT

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.combo.id,
            "name": self.combo.name,
            "page": self.combo.page,
            "parts": [part.as_dict() for part in self.combo.parts],
            "substances": {name: row.as_dict() for name, row in self.substances.items()},
            "disputes": [dispute.as_dict() for dispute in self.disputes],
            "notes": list(self.notes),
            "has_dispute": self.has_dispute,
        }
