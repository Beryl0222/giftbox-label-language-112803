"""逐句生成依据清单：某句为什么能用、为什么不能交、对应哪份材料。

编辑与渠道要能拿到“每次修改依据的材料”。这里不重新判断结论，只把
:class:`~giftbox.model.Claim` 与 :class:`~giftbox.model.Dispute` 的来源、
生效日期、替换关系摊平成可引用的条目。
"""
from __future__ import annotations

from typing import Any

from .model import Claim, Dispute, ASPECT_NAMES, ingredient_label, production_label


def claim_entry(claim: Claim) -> dict[str, Any]:
    return {
        "kind": "claim",
        "source": claim.source,
        "supplier": claim.supplier,
        "item": claim.item,
        "type": claim.type,
        "aspect": claim.aspect,
        "aspect_name": ASPECT_NAMES.get(claim.aspect, claim.aspect),
        "substance": claim.substance,
        "status": claim.status,
        "detail": claim.detail,
        "qualifier": claim.qualifier,
        "effective": claim.effective.isoformat(),
        "replaces": list(claim.replaces),
    }


def dispute_entry(dispute: Dispute) -> dict[str, Any]:
    return {
        "kind": "dispute",
        "source": dispute.source,
        "supplier": dispute.supplier,
        "item": dispute.item,
        "type": dispute.type,
        "substance": dispute.substance,
        "claimed": dispute.status,
        "effective": dispute.effective.isoformat(),
        "reasons": list(dispute.reasons),
    }


def citations_for(status, substance: str) -> dict[str, Any]:
    """某配法在某种物质上的依据，按配件列出。"""
    row = status.substances.get(substance)
    if row is None:
        return {"substance": substance, "parts": []}
    parts = []
    for part in row.parts:
        parts.append({
            "part": part.part.spec,
            "ingredient": ingredient_label(part.ingredient),
            "production": production_label(part.production),
            "status": part.status,
            "claims": [claim_entry(claim) for claim in part.claims],
            "notes": list(part.notes),
        })
    return {
        "substance": substance,
        "status": row.status,
        "parts": parts,
        "disputes": [dispute_entry(dispute) for dispute in status.disputes
                     if dispute.substance in (substance, "坚果")],
    }
