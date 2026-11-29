"""从供应商文书抽取可追溯的声明。

文书的写法很杂：有的把配料、生产接触和“已排除”写在同一句，有的只在
表注里交代某个型号，有的用“上述果酱”省略对象。这里不做全文意译，只把
能落到“哪份配料、哪个型号、配料还是生产接触、哪种物质”的内容记成
:class:`Claim`；落不下去的写成 :class:`Dispute`，留给人工追问。

关键约束：

* ``RULE`` 记录界定本目录的物质；正文里的“坚果”按类别展开为目录物质。
* “不含”只否定同一否定范围内的物质；“不含 X 但可能接触 X”是配料与
  生产接触两条不同方面的声明，不能合成一句“排除 X”。
* “未提供/未提交/暂无资料”记为未知，绝不改写成排除。
* 更正（``replaces``）只替换同一供应商、同一原料号、型号相容且文书明确
  提到的方面；新文书没有再说到的物质不会自动沿用旧结论。
* 转述（“经销员称”）、未说明型号或来源的说法只作为异议，不作为声明。
* 对象写成“上述两份酱”而本记录只有一份配料时，否定对象无法确定，转成
  异议。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Iterable

from .model import (
    ASPECT_INGREDIENT, ASPECT_PRODUCTION, CLASS_NUT, CONTACT, CONTAINS,
    INSUFFICIENT, ST_CONTAINS, ST_CONTACT, ST_EXCLUDED, ST_NO_CONTACT,
    ST_UNKNOWN, Claim, Dispute,
)

SENTENCE_END = re.compile(r"[。；;]")
CLAUSE_END = re.compile(r"[，,]")
LIST_SPLIT = re.compile(r"[、，,]|和|与")
CONTRAST = re.compile(r"但|而|不过")

NEGATION_WORDS = re.compile(r"不含|未含|未加|没有(?:加|使用|添加)?|排除")
ZERO_CONTACT_WORDS = re.compile(r"不接触|未接触|不共线|无接触|也不接触")
CONTACT_WORDS = re.compile(r"可能接触|接触")
LINE_WORDS = re.compile(r"共线|生产线|包装线|产线")
UNKNOWN_WORDS = re.compile(r"未提供|未提交|未说明|未提及|暂无资料|不明|无法确认|不可追溯|无法追溯")
UNSUPPORTED_WORDS = re.compile(r"经销员|代理|转述|口头|据称|据说|客服称")
INGREDIENT_MARKER = re.compile(r"(?:配料|成分|配方)(?:是|为|：|:|\s)*(?P<list>[^。；]*)")
CONTAINS_WORDS = re.compile(r"含有|含(?![有])|加入|添加|使用")
SUBJECT_AMBIGUOUS = re.compile(r"上述[^。；]{0,6}?(?:两|二|三|多)份")

DATE_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_date(value: Any) -> dt.date | None:
    if isinstance(value, str) and DATE_TEXT.match(value):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def split_sentences(body: str) -> list[str]:
    return [part.strip() for part in SENTENCE_END.split(body) if part.strip()]


def split_clauses(sentence: str) -> list[str]:
    return [part.strip() for part in CLAUSE_END.split(sentence) if part.strip()]


def rule_substances(records: dict[str, dict]) -> list[str]:
    """``RULE`` 里的物质目录；没有规则时不做物质展开。"""
    for record in records.values():
        if record["kind"] == "说明口径":
            substances = record.get("attrs", {}).get("substances")
            if isinstance(substances, list) and substances and all(
                    isinstance(name, str) and name for name in substances):
                return list(dict.fromkeys(substances))
    return []


def _mentions(text: str, substances: Iterable[str]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for substance in substances:
        for match in re.finditer(re.escape(substance), text):
            found.append((match.start(), substance))
    for match in re.finditer(CLASS_NUT, text):
        found.append((match.start(), CLASS_NUT))
    found.sort()
    return found


def _mentioned_substances(text: str, substances: Iterable[str]) -> list[str]:
    seen: list[str] = []
    for _, substance in _mentions(text, substances):
        if substance not in seen:
            seen.append(substance)
    return seen


def _expand(substance: str, substances: Iterable[str]) -> list[str]:
    return list(substances) if substance == CLASS_NUT else [substance]


def _negated_targets(text: str, substances: Iterable[str]) -> tuple[list[str], bool]:
    """返回（否定范围里的物质，是否有否定动词）。"""
    targets: list[str] = []
    for match in NEGATION_WORDS.finditer(text):
        tail = CONTRAST.split(text[match.end():], 1)[0]
        for substance in _mentioned_substances(tail, substances):
            targets.extend(_expand(substance, substances))
    return list(dict.fromkeys(targets)), bool(NEGATION_WORDS.search(text))


def _type_in(text: str, types: list[str]) -> str | None:
    found = [name for name in types if name in text]
    return found[0] if len(found) == 1 else None


def _ingredient_list(sentence: str, substances: list[str]) -> list[tuple[str, str]]:
    """配料列表里的物质视为具体成分（含杏仁碎即含杏仁）。"""
    match = INGREDIENT_MARKER.search(sentence)
    if not match:
        return []
    listing = match.group("list")
    if re.search(r"见表|详见|如下", listing) and not _mentioned_substances(listing, substances):
        return []
    found: list[tuple[str, str]] = []
    for piece in LIST_SPLIT.split(listing):
        if NEGATION_WORDS.search(piece):
            continue
        for substance in _mentioned_substances(piece, substances):
            for expanded in _expand(substance, substances):
                found.append((expanded, "specific" if substance != CLASS_NUT else "class"))
    return found


def _claims_from_sentence(
    *, source: str, supplier: str, item: str, type_name: str | None,
    sentence: str, substances: list[str], effective: dt.date,
    types: list[str] | None = None, declared: set[str] | None = None,
    replaces: tuple[str, ...] = (), replaced_aspects: frozenset[str] = frozenset(),
) -> tuple[list[Claim], list[Dispute]]:
    types = types or []
    declared = declared if declared is not None else set()
    claims: list[Claim] = []
    disputes: list[Dispute] = []
    last_mentions: list[str] = []

    def emit(substance: str, aspect: str, status: str, text: str,
             *, detail: str = "specific", qualifier: str | None = None) -> None:
        claims.append(Claim(
            source=source, supplier=supplier, item=item, type=type_name,
            aspect=aspect, substance=substance, status=status, effective=effective,
            detail=detail, qualifier=qualifier,
            replaces=replaces,
            replaced_aspects=replaced_aspects if replaces else frozenset(),
        ))

    # 配料列表先整体取，避免“配料杏、糖、杏仁碎”被逗号拆散后丢掉“杏”的语境。
    listed = _ingredient_list(sentence, substances)
    for substance, detail in listed:
        # “原配方”句里的配料是历史信息，不能覆盖当前配料表。
        if "原配方" in sentence:
            emit(substance, ASPECT_INGREDIENT, ST_UNKNOWN, sentence,
                 detail="class", qualifier="original-formula")
            continue
        emit(substance, ASPECT_INGREDIENT, ST_CONTAINS, sentence, detail=detail)
        declared.add(substance)

    for clause in split_clauses(sentence):
        mentions = _mentioned_substances(clause, substances)
        if re.search(r"(?:其他|其余)[^，,。；]*(?:接触|风险)[^，,。；]*(?:暂无|未|无)", clause):
            # 这条只说“其他”物质的生产接触没有资料，不能顺带否定本句已列明的成分。
            for substance in _mentioned_substances(sentence, substances):
                if substance in clause:
                    continue
                emit(substance, ASPECT_PRODUCTION, ST_UNKNOWN, clause, detail="specific")
            continue
        clause_type = _type_in(clause, types)
        negated, has_negation = _negated_targets(clause, substances)
        production_context = bool(LINE_WORDS.search(clause) or CONTACT_WORDS.search(clause))

        if has_negation and not negated:
            if SUBJECT_AMBIGUOUS.search(clause):
                disputes.append(Dispute(
                    source=source, supplier=supplier, item=item, type=type_name,
                    substance=CLASS_NUT, status=INSUFFICIENT, effective=effective,
                    reasons=("否定对象写成多份配料，本记录无法确定指哪一份",),
                ))
            elif mentions:
                # “配料未加坚果”且本句已界定物质：按类别否定。
                for substance in mentions:
                    for expanded in _expand(substance, substances):
                        emit(expanded, ASPECT_INGREDIENT, ST_EXCLUDED, clause,
                             detail="class" if substance == CLASS_NUT else "specific")
                negated = [expanded for substance in mentions for expanded in _expand(substance, substances)]

        original_formula = "原配方" in clause
        qualifier = "plan-enumerated" if "本计划" in clause else None
        detail = "specific" if (qualifier == "plan-enumerated" or any(
            s != CLASS_NUT for s in _mentioned_substances(clause, substances))) else "class"
        for substance in negated:
            if original_formula:
                # “原配方未加”只说明历史配方，不能当作当前配料的排除。
                emit(substance, ASPECT_INGREDIENT, ST_UNKNOWN, clause,
                     detail="class", qualifier="original-formula")
            else:
                emit(substance, ASPECT_INGREDIENT, ST_EXCLUDED, clause,
                     detail=detail, qualifier=qualifier)
                declared.discard(substance)

        if CONTACT_WORDS.search(clause) or LINE_WORDS.search(clause):
            if ZERO_CONTACT_WORDS.search(clause):
                subjects = mentions or last_mentions
                if not subjects and (type_name is not None or not types):
                    subjects = list(substances)
                for substance in subjects:
                    for expanded in _expand(substance, substances):
                        emit(expanded, ASPECT_PRODUCTION, ST_NO_CONTACT, clause)
            elif UNKNOWN_WORDS.search(clause):
                subjects = mentions or last_mentions
                if "其他" in clause:
                    pool = subjects or list(substances)
                    subjects = [s for s in pool if s not in declared]
                    if not subjects:
                        subjects = [s for s in substances if s not in declared]
                if not subjects and (type_name is not None or not types):
                    subjects = [s for s in substances if s not in declared] if "其他" in clause else list(substances)
                for substance in subjects:
                    for expanded in _expand(substance, substances):
                        emit(expanded, ASPECT_PRODUCTION, ST_UNKNOWN, clause,
                             detail="class" if substance == CLASS_NUT else "specific")
            else:
                # “与含杏仁产品共线，可能接触”的后半句承接前半句的对象。
                subjects = mentions or last_mentions
                if not subjects and replaces and re.search(r"仅|只|非", clause):
                    # 更正文书里“仅更正……生产接触，非……材料”是在划定替换范围，
                    # 不是新的接触事实。
                    continue
                if not subjects:
                    disputes.append(Dispute(
                        source=source, supplier=supplier, item=item, type=type_name,
                        substance=CLASS_NUT, status=INSUFFICIENT, effective=effective,
                        reasons=("接触声明未写明对象",),
                    ))
                for substance in subjects:
                    for expanded in _expand(substance, substances):
                        emit(expanded, ASPECT_PRODUCTION, ST_CONTACT, clause,
                             detail="class" if substance == CLASS_NUT else "specific")

        if not production_context and not has_negation:
            for substance in mentions:
                if substance == CLASS_NUT:
                    continue
                if CONTAINS_WORDS.search(clause):
                    emit(substance, ASPECT_INGREDIENT, ST_CONTAINS, clause)
                    declared.add(substance)

        if UNKNOWN_WORDS.search(clause) and not production_context and not has_negation:
            subjects = mentions or last_mentions
            for substance in subjects:
                for expanded in _expand(substance, substances):
                    emit(expanded, ASPECT_INGREDIENT, ST_UNKNOWN, clause)

        if mentions:
            last_mentions = mentions

    if UNSUPPORTED_WORDS.search(sentence):
        subjects = {claim.substance for claim in claims} or {CLASS_NUT}
        claims = []
        for substance in subjects:
            disputes.append(Dispute(
                source=source, supplier=supplier, item=item, type=type_name,
                substance=substance, status=INSUFFICIENT, effective=effective,
                reasons=("仅有转述，缺书面依据",),
            ))
    return claims, disputes


def _book_types(record: dict) -> list[str]:
    types = record["attrs"].get("types")
    if not isinstance(types, list):
        return []
    return [name for name in types if isinstance(name, str) and name]


def _extract_book(record: dict, substances: list[str]) -> tuple[list[Claim], list[Dispute]]:
    attrs = record["attrs"]
    supplier = attrs.get("supplier")
    item = attrs.get("item")
    effective = parse_date(attrs.get("effective"))
    if not isinstance(supplier, str) or not isinstance(item, str) or effective is None:
        return [], []
    types = _book_types(record)
    type_names: list[str | None] = list(types) if types else [None]
    claims: list[Claim] = []
    disputes: list[Dispute] = []
    declared_by_type: dict[str | None, set[str]] = {name: set() for name in type_names}

    for type_name in type_names:
        declared = declared_by_type[type_name]
        for sentence in split_sentences(record["body"]):
            mentioned_types = [name for name in types if name in sentence]
            if type_name is not None and mentioned_types and type_name not in mentioned_types:
                continue
            if "表下注" in sentence and type_name is not None:
                note = sentence.split("表下注", 1)[1].split("：", 1)[-1]
                for piece in re.split(r"[，,]", note):
                    if type_name not in piece:
                        continue
                    new_claims, new_disputes = _claims_from_sentence(
                        source=record["id"], supplier=supplier, item=item,
                        type_name=type_name, sentence=piece, substances=substances,
                        effective=effective, types=types, declared=declared)
                    claims.extend(new_claims)
                    disputes.extend(new_disputes)
                continue
            new_claims, new_disputes = _claims_from_sentence(
                source=record["id"], supplier=supplier, item=item,
                type_name=type_name, sentence=sentence, substances=substances,
                effective=effective, types=types, declared=declared)
            claims.extend(new_claims)
            disputes.extend(new_disputes)
    return _dedupe(claims), disputes


def _dedupe(claims: list[Claim]) -> list[Claim]:
    seen = set()
    result = []
    for claim in claims:
        key = (claim.key, claim.status, claim.detail, claim.qualifier)
        if key in seen:
            continue
        seen.add(key)
        result.append(claim)
    return result


def _correction_aspects(body: str) -> frozenset[str]:
    aspects: set[str] = set()
    if re.search(r"(?:替换|更正|更新)[^。；]*(?:配料|成分|配方)|(?:配料|成分|配方)[^。；]*(?:替换|更正)", body):
        aspects.add(ASPECT_INGREDIENT)
    if re.search(r"(?:替换|更正|更新)[^。；]*(?:生产|接触|产线)|(?:生产|接触|产线)[^。；]*(?:替换|更正)", body):
        aspects.add(ASPECT_PRODUCTION)
    return frozenset(aspects or {ASPECT_INGREDIENT})


def _extract_correction(record: dict, substances: list[str],
                        by_id: dict[str, dict]) -> tuple[list[Claim], list[Dispute]]:
    attrs = record["attrs"]
    replaces = [ref for ref in attrs.get("replaces", []) if isinstance(ref, str)] \
        if isinstance(attrs.get("replaces"), list) else []
    supplier = attrs.get("supplier")
    effective = parse_date(attrs.get("effective"))
    if not replaces or not isinstance(supplier, str) or effective is None:
        return [], []
    claims: list[Claim] = []
    disputes: list[Dispute] = []
    aspects = _correction_aspects(record["body"])

    for target in replaces:
        replaced = by_id.get(target)
        if replaced is None or replaced["kind"] != "供应商配料书":
            disputes.append(Dispute(
                source=record["id"], supplier=supplier, item=target, type=None,
                substance=CLASS_NUT, status=INSUFFICIENT, effective=effective,
                reasons=("替换对象不是配料书，无法确定适用范围",),
                targets=tuple(replaces)))
            continue
        replaced_attrs = replaced["attrs"]
        if replaced_attrs.get("supplier") != supplier:
            disputes.append(Dispute(
                source=record["id"], supplier=supplier,
                item=str(replaced_attrs.get("item")), type=None,
                substance=CLASS_NUT, status=INSUFFICIENT, effective=effective,
                reasons=("更正声明的供应商与被替换文书不一致",),
                targets=tuple(replaces)))
            continue
        item = replaced_attrs.get("item")
        if not isinstance(item, str):
            continue
        replaced_types = replaced_attrs.get("types") if isinstance(replaced_attrs.get("types"), list) else []
        for sentence in split_sentences(record["body"]):
            # 说明替换范围的句子（“仅替换……非……材料”）不是配料事实。
            if re.search(r"替换|更正|非[^，。]*(?:材料|供货)", sentence) and not re.search(
                    r"加入|含有|含(?![有])|不含|未加|接触|共线", sentence):
                continue
            mentioned = [name for name in replaced_types if name in sentence]
            type_names: list[str | None] = mentioned or (list(replaced_types) or [None])
            for type_name in type_names:
                new_claims, new_disputes = _claims_from_sentence(
                    source=record["id"], supplier=supplier, item=item,
                    type_name=type_name, sentence=sentence, substances=substances,
                    effective=effective, types=list(replaced_types),
                    replaces=tuple(replaces), replaced_aspects=aspects)
                claims.extend(new_claims)
                disputes.extend(new_disputes)
    return _dedupe(claims), disputes


def _statement_disputes(record: dict, substances: list[str],
                        by_id: dict[str, dict]) -> list[Dispute]:
    attrs = record["attrs"]
    supplier = attrs.get("supplier") if isinstance(attrs.get("supplier"), str) else "?"
    effective = parse_date(attrs.get("effective")) or dt.date.min
    targets = [ref for ref in record.get("refs", []) if isinstance(ref, str)]
    entries: list[tuple[str, str | None]] = []
    for target in targets:
        source = by_id.get(target)
        if source is None or source["kind"] != "供应商配料书":
            continue
        item = source["attrs"].get("item")
        if not isinstance(item, str):
            continue
        types = source["attrs"].get("types")
        if isinstance(types, list):
            for name in types:
                if isinstance(name, str):
                    entries.append((item, name))
        else:
            entries.append((item, None))
    if not entries:
        entries = [("?", None)]

    reasons: list[str] = []
    if UNSUPPORTED_WORDS.search(record["body"]):
        reasons.append("仅有转述，缺书面依据")
    if re.search(r"未说明|未提交|未指明|不可追溯|无法追溯", record["body"]):
        reasons.append("未说明适用型号或来源")
    if re.search(r"所有|全部|都", record["body"]) and len({item for item, _ in entries}) * len(entries) > 1:
        reasons.append("把类别说法覆盖到多个型号，超出凭证范围")

    disputes = []
    for item, type_name in entries:
        disputes.append(Dispute(
            source=record["id"], supplier=supplier, item=item, type=type_name,
            substance=CLASS_NUT, status=INSUFFICIENT, effective=effective,
            reasons=tuple(reasons) or ("凭证不足以支撑绝对声明",),
            targets=tuple(targets),
        ))
    return disputes


def extract_claims(records: dict[str, dict]) -> tuple[list[Claim], list[Dispute]]:
    substances = rule_substances(records)
    claims: list[Claim] = []
    disputes: list[Dispute] = []
    for record_id in records:
        record = records[record_id]
        kind = record["kind"]
        if kind == "供应商配料书":
            new_claims, new_disputes = _extract_book(record, substances)
        elif kind == "更正通知":
            new_claims, new_disputes = _extract_correction(record, substances, records)
        elif kind == "供应商说明":
            new_claims, new_disputes = [], _statement_disputes(record, substances, records)
        else:
            continue
        claims.extend(new_claims)
        disputes.extend(new_disputes)
    return claims, disputes


def apply_replacements(claims: list[Claim], as_of: dt.date | None = None) -> list[Claim]:
    """按生效日期移除被明确替换的方面。

    新文书只替换它写明的方面（通常只是配料）。被替换方面中，新文书没有再
    提到的物质不会被旧结论顶上来，因此之后的汇总会把它们当成未知。

    给定 ``as_of`` 时，只对评估日已生效的更正生效；这样回溯旧页面时能看到
    当时实际依据的旧文书。
    """
    by_source: dict[str, list[Claim]] = {}
    for claim in claims:
        by_source.setdefault(claim.source, []).append(claim)
    removed: set[int] = set()
    for claim in claims:
        if not claim.replaces:
            continue
        if as_of is not None and claim.effective > as_of:
            continue
        for target in claim.replaces:
            for old in by_source.get(target, []):
                if old.supplier != claim.supplier:
                    continue
                if old.item != claim.item:
                    continue
                if old.type is not None and claim.type is not None and old.type != claim.type:
                    continue
                if old.aspect not in claim.replaced_aspects:
                    continue
                if claim.effective < old.effective:
                    continue
                removed.add(id(old))
    return [claim for claim in claims if id(claim) not in removed]
