"""把配料声明按具体配法汇总。

配法的 ``parts`` 指向原料号（可带型号）。这里先确定每个原料实际用的是哪份
供应商文书，再挑出与型号相容、在评估日已生效的声明。被更正替换掉的旧声明
不再参与汇总；新文书没有覆盖到的物质保持“证据不够”，不会自动沿用旧结论。
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import re

from .model import (
    ASPECT_INGREDIENT, ASPECT_PRODUCTION, CONTACT, CONTAINS, EXCLUDED,
    ST_CONTAINS, ST_CONTACT, ST_EXCLUDED, ST_NO_CONTACT, ST_UNKNOWN,
    Claim, Combo, ComboStatus, Dispute, Part, PartStatus, SubstanceStatus,
    overall_label, worst, worst_production,
)

PRODUCT = re.compile(r"^([一-鿿]{2,4})([一-鿿]{1,6}(?:酱|果饼|果盘|糕点|饼|糖|茶))")


@dataclasses.dataclass(frozen=True)
class BookRef:
    id: str
    supplier: str
    item: str
    types: tuple[str, ...]
    product: str | None
    effective: dt.date


def build_books(records: dict[str, dict]) -> list[BookRef]:
    books = []
    for record_id, record in records.items():
        if record["kind"] != "供应商配料书":
            continue
        attrs = record["attrs"]
        item = attrs.get("item")
        supplier = attrs.get("supplier")
        if not isinstance(item, str) or not isinstance(supplier, str):
            continue
        from .extract import parse_date
        effective = parse_date(attrs.get("effective")) or dt.date.min
        types = tuple(t for t in attrs.get("types", []) if isinstance(t, str)) \
            if isinstance(attrs.get("types"), list) else ()
        product_match = PRODUCT.match(record["body"].strip())
        product = product_match.group(2) if product_match else None
        books.append(BookRef(record_id, supplier, item, types, product, effective))
    return books


def product_ambiguities(books: list[BookRef]) -> dict[str, list[tuple[str, str]]]:
    """同名产品对应的（供应商, 原料号）；多于一条即需要点明实际文书。"""
    by_product: dict[str, list[tuple[str, str]]] = {}
    for book in books:
        if book.product:
            by_product.setdefault(book.product, []).append((book.supplier, book.item))
    return {name: sorted(set(pairs)) for name, pairs in by_product.items() if len(set(pairs)) > 1}


def combos(records: dict[str, dict], books: list[BookRef]) -> list[Combo]:
    pages = _pages_by_combo(records)
    result = []
    for record_id, record in records.items():
        if record["kind"] != "配法":
            continue
        attrs = record["attrs"]
        name = attrs.get("combo") if isinstance(attrs.get("combo"), str) else record["body"].split("，", 1)[0]
        parts = _parts(record, books)
        page = pages.get(record_id) or attrs.get("page") or ""
        if isinstance(attrs.get("page"), str):
            page = attrs["page"]
        result.append(Combo(
            id=record_id, name=str(name), page=str(page), parts=parts,
            refs=tuple(ref for ref in record.get("refs", []) if isinstance(ref, str)),
            body=record["body"],
        ))
    return result


def _pages_by_combo(records: dict[str, dict]) -> dict[str, str]:
    pages: dict[str, str] = {}
    for record in records.values():
        if record["kind"] in ("中文稿", "英文稿") and isinstance(record["attrs"].get("page"), str):
            for ref in record.get("refs", []):
                if isinstance(ref, str) and ref in records and records[ref]["kind"] == "配法":
                    pages.setdefault(ref, record["attrs"]["page"])
    return pages


def _parts(record: dict, books: list[BookRef]) -> list[Part]:
    attrs = record["attrs"]
    raw = attrs.get("parts")
    if not isinstance(raw, list):
        return []
    suppliers = attrs.get("suppliers") if isinstance(attrs.get("suppliers"), dict) else {}
    parts = []
    for entry in raw:
        if not isinstance(entry, str) or not entry.strip():
            continue
        token = entry.strip()
        explicit_supplier = suppliers.get(token) if isinstance(suppliers.get(token), str) else None
        if "/" in token:
            explicit_supplier, token = token.split("/", 1)
        item, _, type_name = token.partition(":")
        item = item.strip()
        type_name = type_name.strip() or None
        supplier = explicit_supplier
        candidates: list[tuple[str, str]] = []
        if supplier is None and not any(book.item == item for book in books):
            # 配方只写品名：找出所有同名产品。唯一对应时才能落到原料号。
            by_product = [(book.supplier, book.item) for book in books if book.product == item]
            unique = list(dict.fromkeys(by_product))
            if len(unique) == 1:
                supplier, item = unique[0]
            elif len(unique) > 1:
                candidates = unique
        elif supplier is None:
            item_suppliers = {book.supplier for book in books if book.item == item}
            if len(item_suppliers) == 1:
                supplier = next(iter(item_suppliers))
        parts.append(Part(item=item, type=type_name, supplier=supplier,
                          candidates=tuple(candidates)))
    return parts


def _type_matches(part: Part, claim: Claim) -> bool:
    if claim.type is None:
        return True
    return claim.type == part.type


def _type_claims(claims: list[Claim], part: Part) -> list[Claim]:
    """该配法型号适用的声明，供稿件核对时区分“型级排除”和“整份排除”。"""
    return [claim for claim in claims
            if claim.item == part.item
            and (part.supplier is None or claim.supplier == part.supplier)
            and _type_matches(part, claim)]


def _select(claims: list[Claim], part: Part, aspect: str, substance: str,
            as_of: dt.date) -> list[Claim]:
    candidates = [
        claim for claim in claims
        if claim.item == part.item
        and (part.supplier is None or claim.supplier == part.supplier)
        and claim.aspect == aspect
        and claim.substance == substance
        and claim.effective <= as_of
        and _type_matches(part, claim)
    ]
    if not candidates:
        return []
    latest = max(claim.effective for claim in candidates)
    return [claim for claim in candidates if claim.effective == latest]


def _latest_status(claims: list[Claim], aspect: str, substance: str, as_of: dt.date,
                   part: Part, books: list[BookRef]) -> tuple[str, tuple[Claim, ...], list[str]]:
    notes: list[str] = []
    if part.candidates:
        names = "、".join(f"{supplier}/{item}" for supplier, item in part.candidates)
        return ST_UNKNOWN, (), [f"品名 {part.item} 同时对应 {names}，须先确定实际所用文书"]
    item_books = [book for book in books if book.item == part.item]
    if not item_books:
        return ST_UNKNOWN, (), [f"找不到原料 {part.item} 的供应商配料书"]
    if part.supplier is None:
        suppliers = sorted({book.supplier for book in item_books})
        if len(suppliers) > 1:
            return ST_UNKNOWN, (), [f"原料 {part.item} 有两个供应商（{'、'.join(suppliers)}），未确定实际所用文书"]
        return ST_UNKNOWN, (), [f"原料 {part.item} 的供应商未确定"]
    supplier_books = [book for book in item_books if book.supplier == part.supplier]
    if not supplier_books:
        return ST_UNKNOWN, (), [f"{part.supplier} 没有 {part.item} 的配料书"]
    if part.type is None and any(book.types for book in supplier_books):
        typed = sorted({t for book in supplier_books for t in book.types})
        return ST_UNKNOWN, (), [f"{part.item} 只按型号声明（{'、'.join(typed)}），配法未指明型号"]
    if part.type is not None and any(book.types for book in supplier_books):
        if not any(part.type in book.types for book in supplier_books):
            return ST_UNKNOWN, (), [f"{part.item} 没有型号 {part.type}"]

    selected = _select(claims, part, aspect, substance, as_of)
    if not selected:
        if part.type is not None:
            # 型号明确但没有该型号的说明：不能拿整份说法顶替。
            notes.append(f"{part.item}:{part.type} 没有{_aspect_name(aspect)}声明")
        elif not any(claim.type is not None for claim in claims
                     if claim.item == part.item
                     and (part.supplier is None or claim.supplier == part.supplier)):
            # 整份配料书都没提到这种物质，说明它不在供应商交代的范围内。
            notes.append(f"{part.item} 的文书没有交代{substance}的{_aspect_name(aspect)}情况")
        else:
            notes.append(f"{part.item} 的{substance}{_aspect_name(aspect)}情况没有可用的型号对应说明")
        return ST_UNKNOWN, (), notes

    statuses = {claim.status for claim in selected}
    if aspect == ASPECT_INGREDIENT:
        if ST_CONTAINS in statuses:
            return ST_CONTAINS, tuple(selected), notes
        if ST_EXCLUDED in statuses:
            return ST_EXCLUDED, tuple(selected), notes
        return ST_UNKNOWN, tuple(selected), notes
    if ST_CONTACT in statuses:
        return ST_CONTACT, tuple(selected), notes
    if ST_NO_CONTACT in statuses:
        return ST_NO_CONTACT, tuple(selected), notes
    return ST_UNKNOWN, tuple(selected), notes


def _aspect_name(aspect: str) -> str:
    return "配料" if aspect == ASPECT_INGREDIENT else "生产接触"


def _part_status(part: Part, substance: str, active: list[Claim], as_of: dt.date,
                 books: list[BookRef]) -> PartStatus:
    ingredient, ingredient_claims, n1 = _latest_status(
        active, ASPECT_INGREDIENT, substance, as_of, part, books)
    production, production_claims, n2 = _latest_status(
        active, ASPECT_PRODUCTION, substance, as_of, part, books)
    overall = overall_label(ingredient, production)
    return PartStatus(
        part=part, ingredient=ingredient, production=production, status=overall,
        claims=tuple(sorted(ingredient_claims + production_claims,
                            key=lambda claim: (claim.source, claim.aspect))),
        notes=tuple(n1 + n2),
    )


def part_type_scope(part: Part, substance: str, active: list[Claim]) -> str | None:
    """该配件的排除是否只写到型号，而不是整份配料。"""
    typed = [claim for claim in _type_claims(active, part)
             if claim.aspect == ASPECT_INGREDIENT and claim.substance == substance
             and claim.status == ST_EXCLUDED and claim.type is not None]
    whole = [claim for claim in _type_claims(active, part)
             if claim.aspect == ASPECT_INGREDIENT and claim.substance == substance
             and claim.status == ST_EXCLUDED and claim.type is None]
    if typed and not whole:
        return typed[-1].type
    return None


def _combo_disputes(combo: Combo, disputes: list[Dispute]) -> tuple[Dispute, ...]:
    """只把真正牵涉本配法所用型号的异议挂上来。

    供应商说明说“这批都不含”但没说型号时，不能把甲型的异议带到只用乙型的
    搭配上；型号未定的异议只在该配件本就无型号时才算牵涉。
    """
    matched = []
    for dispute in disputes:
        for part in combo.parts:
            if part.item != dispute.item:
                continue
            if part.candidates:
                if dispute.supplier in {supplier for supplier, _ in part.candidates}:
                    matched.append(dispute)
                    break
                continue
            if dispute.supplier not in (part.supplier, "?"):
                continue
            if dispute.type and dispute.type != part.type:
                continue
            matched.append(dispute)
            break
    return tuple(matched)


def _notes_for_combo(combo: Combo, parts: list[PartStatus], books: list[BookRef]) -> list[str]:
    notes = []
    for part in combo.parts:
        if part.candidates:
            notes.append(f"品名 {part.item} 同时对应多家供应商的原料，须先确定实际所用文书")
        candidates = [book for book in books if book.item == part.item]
        if len({book.supplier for book in candidates}) > 1 and part.supplier is None:
            notes.append(f"原料号 {part.item} 同时供自多个供应商，须先确定实际所用文书")
    return list(dict.fromkeys(notes))


def resolve_combos(records: dict[str, dict], claims: list[Claim], disputes: list[Dispute],
                   as_of: dt.date | None = None) -> tuple[list[ComboStatus], dt.date, list[BookRef]]:
    books = build_books(records)
    substances = _substances(records)
    if as_of is None:
        dates = [claim.effective for claim in claims] + [
            parse for record in records.values()
            if (parse := _record_effective(record)) is not None]
        as_of = max(dates) if dates else dt.date.today()

    active = claims  # 调用方应已用 apply_replacements 处理被替换的旧声明
    result = []
    for combo in combos(records, books):
        rows: dict[str, SubstanceStatus] = {}
        part_statuses_by_substance: dict[str, list[PartStatus]] = {}
        for substance in substances:
            part_statuses = [
                _part_status(part, substance, active, as_of, books)
                for part in combo.parts
            ]
            part_statuses_by_substance[substance] = part_statuses
            status = worst([row.status for row in part_statuses])
            ingredients = [row.ingredient for row in part_statuses]
            ingredient = (ST_CONTAINS if ST_CONTAINS in ingredients else
                          ST_EXCLUDED if ingredients and all(item == ST_EXCLUDED for item in ingredients)
                          else ST_UNKNOWN)
            production = worst_production([row.production for row in part_statuses])
            notes = []
            for row in part_statuses:
                notes.extend(row.notes)
            rows[substance] = SubstanceStatus(
                substance=substance, status=status, ingredient=ingredient,
                production=production, parts=tuple(part_statuses),
                notes=tuple(dict.fromkeys(notes)),
            )
        combo_disputes = _combo_disputes(combo, disputes)
        notes = _notes_for_combo(combo, [row for rows in part_statuses_by_substance.values()
                                         for row in rows], books)
        result.append(ComboStatus(combo=combo, substances=rows,
                                  disputes=combo_disputes, notes=tuple(dict.fromkeys(notes))))
    return result, as_of, books


def _record_effective(record: dict) -> dt.date | None:
    from .extract import parse_date
    return parse_date(record.get("attrs", {}).get("effective"))


def _substances(records: dict[str, dict]) -> list[str]:
    from .extract import rule_substances
    return rule_substances(records)


def history_for_part(part: Part, claims: list[Claim], books: list[BookRef]) -> list[Claim]:
    """按生效日期列出与该原料、型号有关的所有声明，便于追查每次修改的依据。"""
    rows = [claim for claim in claims
            if claim.item == part.item
            and (part.supplier is None or claim.supplier == part.supplier)
            and _type_matches(part, claim)]
    return sorted(rows, key=lambda claim: (claim.effective, claim.source))
