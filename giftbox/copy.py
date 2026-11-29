"""核对中文稿、英文稿与当前证据是否一致。

短说明与配料明细由不同编辑维护，因此这里把稿件拆成两层，逐句标出：

* 断言的对象（整盒 / 某个配法 / 某个配料）与范围；
* 断言的是配料成分、生产接触，还是“不含”；
* 对应的是哪份供应商文书、哪次更正。

发现的问题保留原句，方便编辑定位。严重度分三档：``退回``（译文或稿件不能
交付）、``须修改``（与证据或同页另一层矛盾）、``提示``（缺少依据、异议未决
等），以及渠道用的 ``下架/重发``。
"""
from __future__ import annotations

import dataclasses
import re
from typing import Any, Iterable

from .model import (
    CLASS_NUT, CONTACT, CONTAINS, EXCLUDED, NO_CONTACT, ST_CONTAINS,
    ST_CONTACT, ST_EXCLUDED, ST_NO_CONTACT, Claim, Combo, ComboStatus,
    Dispute, Part, PartStatus,
)
from .resolve import BookRef, part_type_scope

SEV_REJECT = "退回"
SEV_REVISE = "须修改"
SEV_INFO = "提示"
SEV_CHANNEL = "下架/重发"

LAYERS = ("short", "detail")
LAYER_NAMES = {"short": "短说明", "detail": "明细", "copy": "整段"}

BOX_WORDS_ZH = re.compile(r"全盒|整盒|整个礼盒|整份|全份|本礼盒|该礼盒|礼盒")
BOX_WORDS_EN = re.compile(r"\b(?:assorted|gift|whole|entire|the)\s+box\b|\bbox\s+is\b", re.I)
EXCL_ZH = re.compile(r"不含|未含|未加|没有(?:加|使用|添加)?|无(?:添加|使用)?")
EXCL_EN = re.compile(
    r"\b(?:does not contain|do not contain|contains?\s+no(?:ne)?|containing no|free from|free of"
    r"|without|no)\b"
    r"|\b(?:nut|almond|cashew)[- ]free\b", re.I)
CONTAINS_ZH = re.compile(r"含有|含(?![有])")
CONTAINS_EN = re.compile(r"\b(?:contains?|containing|with|has|have)\b", re.I)
CONTACT_ZH = re.compile(r"可能接触|共线|接触")
CONTACT_EN = re.compile(
    r"may (?:also )?(?:contain|handle|touch|use|be produced|come into contact)"
    r"|shared (?:equipment|facility|line)"
    r"|produced (?:in|on)|manufactured (?:in|on)|traces of|in contact with", re.I)
NO_CONTACT_EN = re.compile(
    r"\b(?:does not|do not|doesn't|don't)\s+(?:touch|handle|use|contact)"
    r"|\b(?:no|without)\s+(?:contact|shared)", re.I)
NO_CONTACT_ZH = re.compile(r"不接触|未接触|不共线|无接触")
UNKNOWN_ZH = re.compile(r"暂无资料|未提供|未说明|未提交|不明|无法确认")
UNKNOWN_EN = re.compile(
    r"\bnot (?:been )?(?:supplied|provided|available)\b"
    r"|\bno (?:other )?[a-z ]*information\b"
    r"|\b(?:has|have) not been (?:supplied|provided)\b"
    r"|\bunknown\b", re.I)

MARKER = re.compile(r"(短说明|配料明细|明细)\s*[：:]")
EN_TOKENS = {
    "spring": "春", "mountain": "山", "fruit": "鲜果", "cake": "饼糕",
    "jam": "酱", "apricot": "杏", "fresh": "鲜", "pastry": "饼",
    "cookie": "饼干", "biscuit": "饼", "nuts": "坚果", "almond": "杏仁",
    "cashew": "腰果",
    # 供应商名与方位词：英文译稿常以 “North Ridge / West Ridge” 指代供应商。
    "north": "北", "south": "南", "east": "东", "west": "西",
    "ridge": "岭", "bay": "湾", "creek": "溪", "bridge": "桥",
}

EN_SUBSTANCES = {
    "杏仁": re.compile(r"\balmonds?\b", re.I),
    "腰果": re.compile(r"\bcashews?\b", re.I),
    CLASS_NUT: re.compile(r"\b(?:nuts?|tree nuts?)\b", re.I),
}


@dataclasses.dataclass
class Statement:
    doc: str
    page: str
    lang: str
    layer: str
    text: str                 # 落到具体分句，便于退回时定位
    index: int
    kind: str                 # exclusion / contains / contact / no_contact / unknown
    substance: str
    absolute: bool
    combo_ids: tuple[str, ...]
    part_spec: str | None
    sentence: str = ""
    historical: bool = False
    # 句中点了品名（西岭果酱 / the West Ridge jam）却没能在配方里对上配件：
    # 保留为“归属待确认”，不能当成整盒结论，也不能拿来和其他层对质。
    unattributed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "doc": self.doc, "layer": self.layer, "kind": self.kind,
            "substance": self.substance, "absolute": self.absolute,
            "combo_ids": list(self.combo_ids), "part": self.part_spec,
            "text": self.text, "sentence": self.sentence,
            "unattributed": self.unattributed,
        }


@dataclasses.dataclass
class CopyDoc:
    id: str
    page: str
    lang: str
    status: str
    layer_spec: str
    refs: tuple[str, ...]
    combo_ids: tuple[str, ...]
    statements: list[Statement]
    body: str

    def statements_in(self, layers: Iterable[str] | None = None,
                      combo_id: str | None = None) -> list[Statement]:
        layers = set(layers) if layers is not None else None
        return [
            statement for statement in self.statements
            if (layers is None or statement.layer in layers or statement.layer == "copy")
            and (combo_id is None or combo_id in statement.combo_ids)
        ]


@dataclasses.dataclass
class Finding:
    code: str
    severity: str
    message: str
    doc: str
    page: str
    lang: str
    layer: str
    text: str
    combo_ids: tuple[str, ...]
    substance: str | None = None
    part: str | None = None
    sources: tuple[str, ...] = ()
    related_doc: str | None = None
    related_text: str | None = None
    causes: tuple[str, ...] = ()

    @property
    def blocking(self) -> bool:
        return self.severity in (SEV_REJECT, SEV_REVISE, SEV_CHANNEL)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code, "severity": self.severity, "message": self.message,
            "doc": self.doc, "page": self.page, "lang": self.lang,
            "layer": self.layer, "text": self.text,
            "combo_ids": list(self.combo_ids), "substance": self.substance,
            "part": self.part, "sources": list(self.sources),
            "related_doc": self.related_doc, "related_text": self.related_text,
            "causes": list(self.causes), "blocking": self.blocking,
        }


def _sentences(text: str, lang: str) -> list[str]:
    if lang == "zh":
        return [part.strip() for part in re.split(r"[。；;]", text) if part.strip()]
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]


def _clauses(text: str, lang: str) -> list[str]:
    separator = r"[，,]" if lang == "zh" else r"[,;]"
    return [part.strip() for part in re.split(separator, text) if part.strip()]


def _split_layers(body: str, layer_spec: str) -> list[tuple[str, str]]:
    matches = list(MARKER.finditer(body))
    if not matches:
        if "短说明" in layer_spec and "明细" not in layer_spec:
            return [("short", body)]
        if "明细" in layer_spec and "短说明" not in layer_spec:
            return [("detail", body)]
        return [("copy", body)]
    segments: list[tuple[str, str]] = []
    if matches[0].start() > 0:
        prefix = body[:matches[0].start()].strip()
        if prefix:
            layer = "detail" if "明细" in layer_spec else "short"
            segments.append((layer, prefix))
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        segments.append(({"短说明": "short", "明细": "detail", "配料明细": "detail"}[match.group(1)],
                         body[start:end].strip()))
    return segments


def _substances_in(text: str, substances: list[str]) -> list[str]:
    found = [name for name in substances if name in text]
    if CLASS_NUT in text:
        found.append(CLASS_NUT)
    for name, pattern in EN_SUBSTANCES.items():
        if pattern.search(text) and name not in found:
            found.append(name)
    return list(dict.fromkeys(found))


def _english_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z]+", text.lower())


def _english_score(text: str, chinese_name: str) -> int:
    score = 0
    for token in _english_tokens(text):
        mapped = EN_TOKENS.get(token)
        if mapped and any(char in chinese_name for char in mapped):
            score += 1
    return score


def _match_combo(text: str, candidates: list[Combo]) -> str | None:
    for combo in candidates:
        if combo.name and combo.name in text:
            return combo.id
    scores = [(combo, _english_score(text, combo.name)) for combo in candidates]
    best = [combo for combo, score in scores if score >= 2]
    if len(best) == 1:
        return best[0].id
    return None


def _mentions_combo(text: str, combo: Combo) -> bool:
    if combo.name and combo.name in text:
        return True
    return _english_score(text, combo.name) >= 2


def _part_product(part: Part, books: list[BookRef]) -> str | None:
    return next((book.product for book in books
                 if book.item == part.item and book.product), None)


def _english_part_scores(text: str, combo: Combo, books: list[BookRef]) -> dict[str, tuple[int, int]]:
    """英文译稿里以品名或供应商名指配件时的（供应商分, 品名分）。

    先扣掉已经由配法名解释的令牌：“Spring Fruit”说的是配法而不是鲜果盘，
    不能因为 fruit 与“鲜果盘”共用一个字就把句子归给某个配件。供应商名
    比品名更能区分配件（“North Ridge jam” 指北岭的酱，不是西岭的酱）。
    """
    part_names = [(_part_product(part, books) or "") + (part.supplier or "")
                  for part in combo.parts]
    candidates = [
        token for token in _english_tokens(text)
        if not ((mapped := EN_TOKENS.get(token))
                and any(char in combo.name for char in mapped)
                # 与配件名共用的字（如“北”同时是配法名与供应商名）不扣。
                and not any(char in names for char in mapped for names in part_names))
    ]
    # 若扣完已没有任何配件名可依据，说明配法名与配件名天然重合，不能靠扣字
    # 判对象；此时的句子按整句归属处理。
    tokens = candidates or _english_tokens(text)
    scores: dict[str, tuple[int, int]] = {}
    for part in combo.parts:
        product = _part_product(part, books) or ""
        supplier = part.supplier or ""
        supplier_score = sum(
            1 for token in tokens
            if (mapped := EN_TOKENS.get(token)) and any(char in supplier for char in mapped))
        product_score = sum(
            1 for token in tokens
            if (mapped := EN_TOKENS.get(token)) and any(char in product for char in mapped))
        scores[part.spec] = (supplier_score, product_score)
    return scores


def _match_part(text: str, combo: Combo, books: list[BookRef],
                substances: list[str] | None = None) -> str | None:
    """句中直接点名了哪个配件（中文品名、原料号或英文译名）。

    “Spring Fruit / The Mountain Cake option”是配法的名字，不是配件；句中只
    出现配法名时，这句话是配法层面的，不能顺手归给某个品名相近的配件。
    """
    matches: list[Part] = []
    for part in combo.parts:
        product = _part_product(part, books)
        if product and product in text:
            if part.type and part.type in text:
                return part.spec
            matches.append(part)
    if len(matches) == 1 and matches[0].type is None:
        return matches[0].spec
    for part in matches:
        if part.type and (f"{part.type}型" in text or part.type in text):
            return part.spec

    if re.search(r"[A-Za-z]", text) and len(combo.parts) > 1:
        scores = _english_part_scores(text, combo, books)
        best_supplier = max((pair[0] for pair in scores.values()), default=0)
        winners = [spec for spec, pair in scores.items()
                   if pair[0] == best_supplier and best_supplier > 0]
        if len(winners) == 1:
            return winners[0]
        if _mentions_combo(text, combo):
            return None
        best_product = max((pair[1] for pair in scores.values()), default=0)
        winners = [spec for spec, pair in scores.items()
                   if pair[1] == best_product and best_product > 0]
        if len(winners) == 1:
            return winners[0]
        return None

    # 同一配法里只有一个配件含句中提到的物质：该句说的就是它。
    if substances and len(combo.parts) > 1 and not _mentions_combo(text, combo):
        owners = []
        for part in combo.parts:
            product = _part_product(part, books)
            if product and any(name in product for name in substances):
                owners.append(part)
        if len(owners) == 1:
            return owners[0].spec
    return None


def _attribute_parts(statements: list[Statement], combos: list[Combo],
                     books: list[BookRef]) -> None:
    """明细里没有点名配件的句子，沿用同段上一句明确点名的配件。

    只对同一配法、非整盒的句子生效；短说明保持“整盒”层面的对象。
    """
    last: dict[str, tuple[str, str]] = {}
    for statement in statements:
        combo_id = statement.combo_ids[0] if len(statement.combo_ids) == 1 else None
        if statement.part_spec:
            if combo_id:
                last[combo_id] = (statement.part_spec, statement.layer)
            continue
        if statement.layer != "detail" or len(statement.combo_ids) != 1 or _is_box(statement.text):
            continue
        if combo_id in last:
            part_spec, _ = last[combo_id]
            statement.part_spec = part_spec


def _is_box(text: str) -> bool:
    return bool(BOX_WORDS_ZH.search(text) or BOX_WORDS_EN.search(text))


def _classify_layer(spec: str, statement_text: str, lang: str) -> str:
    if spec != "copy":
        return spec
    if _is_box(statement_text) or (lang != "zh" and re.search(r"assorted|gift", statement_text, re.I)):
        return "short"
    return "detail"


def parse_documents(records: dict[str, dict], combos: list[Combo],
                    books: list[BookRef], substances: list[str]) -> list[CopyDoc]:
    documents: list[CopyDoc] = []
    for record_id in records:
        record = records[record_id]
        if record["kind"] not in ("中文稿", "英文稿"):
            continue
        attrs = record["attrs"]
        page = attrs.get("page") if isinstance(attrs.get("page"), str) else ""
        lang = "en" if record["kind"] == "英文稿" else "zh"
        if isinstance(attrs.get("lang"), str):
            lang = attrs["lang"]
        status = attrs.get("status") if isinstance(attrs.get("status"), str) else ""
        layer_spec = attrs.get("layer") if isinstance(attrs.get("layer"), str) else "短说明和明细"
        refs = tuple(ref for ref in record.get("refs", []) if isinstance(ref, str))
        combo_ids = tuple(
            ref for ref in refs if records.get(ref, {}).get("kind") == "配法"
        )
        page_combos = [combo for combo in combos if combo.page == page] if page else []
        candidates = [combo for combo in combos if combo.id in combo_ids] or page_combos
        if not candidates:
            candidates = page_combos
        # 稿件只覆盖本页部分配法时，短说明也只服务这些配法。
        candidates = [combo for combo in candidates if combo.id in combo_ids] or candidates
        statements: list[Statement] = []
        for layer, segment in _split_layers(record["body"], layer_spec):
            for sentence in _sentences(segment, lang):
                stanza_layer = _classify_layer(layer, sentence, lang)
                sentence_combo = _match_combo(sentence, candidates)
                target = next((combo for combo in combos if combo.id == sentence_combo), None)
                target_ids: tuple[str, ...]
                part_spec: str | None = None
                if target is not None:
                    target_ids = (target.id,)
                    part_spec = _match_part(sentence, target, books, substances)
                elif stanza_layer == "short" or _is_box(sentence):
                    target_ids = tuple(combo.id for combo in candidates)
                elif len(candidates) == 1:
                    # 本页只有一款配法，明细不必每句再点一次名。
                    target_ids = (candidates[0].id,)
                    part_spec = _match_part(sentence, candidates[0], books, substances)
                else:
                    target_ids = ()
                clause_statements: list[Statement] = []
                # 逐分句认对象：英文常在同一个句子里用分号并列两个配件，
                # 整句匹配会把两段内容都归到同一个配件上。
                clause_combo = target or (candidates[0] if len(candidates) == 1 else None)
                for clause in _clauses(sentence, lang):
                    # 短说明说的是整盒：即使句中出现“北岭”之类字样，也不归到配件，
                    # 否则会漏掉同一配法里其他含有该物质的配件。
                    clause_part = part_spec if stanza_layer == "detail" else None
                    if clause_combo is not None and stanza_layer == "detail":
                        matched = _match_part(clause, clause_combo, books, substances)
                        if matched:
                            clause_part = matched
                        elif _names_product(clause, lang):
                            # 分句自己点了别的产品，不能沿用上一句的配件。
                            clause_part = None
                    before = len(clause_statements)
                    clause_statements.extend(_clause_statements(
                        record_id, page, lang, stanza_layer, clause, sentence,
                        target_ids, clause_part, substances, len(statements)))
                    if (stanza_layer == "detail" and clause_part is None
                            and _names_product(clause, lang)
                            and clause_combo is not None
                            and not _mentions_combo(clause, clause_combo)):
                        for statement in clause_statements[before:]:
                            statement.unattributed = True
                if (_names_product(sentence, lang) and part_spec is None
                        and target is not None
                        and not _mentions_combo(sentence, target)):
                    # 点名了一个既不是本配法、也不是其配件的产品：归属待确认。
                    for statement in clause_statements:
                        statement.unattributed = True
                statements.extend(clause_statements)
        _attribute_parts(statements, combos, books)
        documents.append(CopyDoc(
            id=record_id, page=page, lang=lang, status=status, layer_spec=layer_spec,
            refs=refs, combo_ids=combo_ids, statements=statements, body=record["body"],
        ))
    return documents


def _clause_statements(doc: str, page: str, lang: str, layer: str, clause: str,
                       sentence: str, combo_ids: tuple[str, ...], part_spec: str | None,
                       substances: list[str], index: int) -> list[Statement]:
    mentions = _substances_in(clause, substances)
    if not mentions:
        if (UNKNOWN_ZH.search(clause) or UNKNOWN_EN.search(clause)) and ("接触" in clause or "contact" in clause.lower()):
            return [Statement(doc, page, lang, layer, clause, index, "unknown",
                              CLASS_NUT, False, combo_ids, part_spec,
                              sentence=sentence)]
        return []
    result: list[Statement] = []
    no_contact = bool(NO_CONTACT_ZH.search(clause) or NO_CONTACT_EN.search(clause))
    contact = bool(CONTACT_ZH.search(clause) or CONTACT_EN.search(clause)) and not no_contact
    exclusion = bool(EXCL_ZH.search(clause) or EXCL_EN.search(clause))
    # “may contain almonds”是接触声明，不能因为出现 contains 就同时记成配料含有。
    contains = (bool(CONTAINS_ZH.search(clause) or CONTAINS_EN.search(clause))
                and not exclusion and not contact)
    if _ingredient_list(clause, substances):
        contains = True

    excluded_targets = _excluded_targets(clause, mentions) if exclusion else []
    for substance in excluded_targets:
        # 短说明本身就是整盒层面；点了别的品名却没对上配件时，在句子层面再标记。
        absolute = part_spec is None and (layer == "short" or _is_box(clause))
        result.append(Statement(doc, page, lang, layer, clause, index, "exclusion",
                                substance, absolute, combo_ids, part_spec,
                                sentence=sentence, historical="原配方" in clause))
    if contains:
        for substance in mentions:
            if substance in excluded_targets:
                continue
            result.append(Statement(doc, page, lang, layer, clause, index, "contains",
                                    substance, False, combo_ids, part_spec,
                                    sentence=sentence))
    if contact:
        for substance in mentions:
            result.append(Statement(doc, page, lang, layer, clause, index, "contact",
                                    substance, False, combo_ids, part_spec,
                                    sentence=sentence))
    if no_contact and not exclusion:
        for substance in mentions:
            result.append(Statement(doc, page, lang, layer, clause, index, "no_contact",
                                    substance, False, combo_ids, part_spec,
                                    sentence=sentence))
    if not result and (UNKNOWN_ZH.search(clause) or UNKNOWN_EN.search(clause)):
        result.append(Statement(doc, page, lang, layer, clause, index, "unknown",
                                mentions[0], False, combo_ids, part_spec,
                                sentence=sentence))
    return result


PRODUCT_ZH = re.compile(r"果酱|杏酱|果饼|果盘|糕点|饼干|酱|饼")
PRODUCT_EN = re.compile(
    r"\b(?:jams?|cakes?|cookies?|biscuits?|pastr(?:y|ies)|fruits?)\b", re.I)


def _names_product(text: str, lang: str) -> bool:
    if lang == "zh":
        return bool(PRODUCT_ZH.search(text))
    return bool(PRODUCT_EN.search(text))


def _ingredient_list(clause: str, substances: list[str]) -> bool:
    return bool(re.search(r"配料|成分|配方", clause)) and any(substance in clause for substance in substances)


def _excluded_targets(clause: str, mentions: list[str]) -> list[str]:
    targets = []
    for match in re.finditer(r"不含|未含|未加|没有|无|not contain|contains no|free from|free of|without|no\b",
                             clause, re.I):
        tail = clause[match.end():]
        for substance in mentions:
            if substance in tail:
                targets.append(substance)
    # “全盒不含坚果”只有一个否定词，tail 已覆盖；若上面没切到则按全句。
    if not targets:
        targets = list(mentions)
    return list(dict.fromkeys(targets))


def _expand(substance: str, substances: list[str]) -> list[str]:
    return list(substances) if substance == CLASS_NUT else [substance]


def _part_rows(status: ComboStatus, substance: str) -> list[PartStatus]:
    row = status.substances.get(substance)
    return list(row.parts) if row else []


def _finding_key(finding: Finding) -> tuple:
    return (finding.code, finding.doc, finding.text, finding.substance, finding.part,
            finding.combo_ids, finding.related_doc)


def analyse_documents(documents: list[CopyDoc], statuses: dict[str, ComboStatus],
                      claims: list[Claim], disputes: list[Dispute],
                      correction_items: dict[str, set[str]]) -> list[Finding]:
    findings: list[Finding] = []
    for document in documents:
        doc_findings = _check_evidence(document, statuses, claims, disputes, correction_items)
        doc_findings += _check_short_vs_detail(document)
        doc_findings += _check_shared_short(document, statuses)
        if document.lang == "en":
            doc_findings += _check_translation(document, documents, statuses)
        findings.extend(doc_findings)
    unique: dict[tuple, Finding] = {}
    for finding in findings:
        unique.setdefault(_finding_key(finding), finding)
    return list(unique.values())


def _check_evidence(document: CopyDoc, statuses: dict[str, ComboStatus],
                    claims: list[Claim], disputes: list[Dispute],
                    correction_items: dict[str, set[str]]) -> list[Finding]:
    findings: list[Finding] = []
    for statement in document.statements:
        if statement.kind not in ("exclusion", "contains", "contact", "no_contact"):
            continue
        if statement.unattributed:
            # 点了品名却对不上配方里的配件：先让编辑确认这句话在说哪一个配件，
            # 不拿它下结论，也不让它和短说明互相作证。
            findings.append(Finding(
                code="UNATTRIBUTED_PART", severity=SEV_REVISE,
                message="句中点了产品名，但没能对应到本配法的配件，无法核对范围；请先确认指哪一个配件。",
                doc=document.id, page=document.page, lang=document.lang,
                layer=statement.layer, text=statement.text,
                combo_ids=statement.combo_ids, substance=statement.substance,
            ))
            continue
        combo_ids = statement.combo_ids or tuple(statuses)
        for substance in _expand(statement.substance, list(statuses[combo_ids[0]].substances)
                                 if combo_ids else []):
            for combo_id in combo_ids:
                status = statuses.get(combo_id)
                if status is None:
                    continue
                rows = _part_rows(status, substance)
                if statement.part_spec:
                    rows = [row for row in rows if row.part.spec == statement.part_spec]
                    if not rows:
                        continue
                if not rows:
                    continue
                ingredient_values = [row.ingredient for row in rows]
                production_values = [row.production for row in rows]
                typed_scopes = {scope for scope in (
                    part_type_scope(row.part, substance, claims) for row in rows
                    if statement.part_spec is None or row.part.spec == statement.part_spec
                ) if scope} if statement.kind == "exclusion" else set()
                typed_scope = typed_scopes.pop() if len(typed_scopes) == 1 else None
                causes = tuple(sorted(
                    correction_items.get(combo_id, set()) &
                    {claim.source for row in rows for claim in row.claims
                     if claim.replaces}))
                codes = _codes_for(statement, ingredient_values, production_values, typed_scope)
                for code, severity, message in codes:
                    findings.append(Finding(
                        code=code, severity=severity, message=message,
                        doc=document.id, page=document.page, lang=document.lang,
                        layer=statement.layer, text=statement.text,
                        combo_ids=(combo_id,), substance=substance,
                        part=statement.part_spec,
                        sources=tuple(sorted({claim.source for row in rows for claim in row.claims})),
                        causes=causes,
                    ))
                if statement.kind in ("exclusion", "contains") and causes and codes:
                    findings.append(Finding(
                        code="STALE_AFTER_CORRECTION", severity=SEV_REVISE,
                        message=f"{'、'.join(causes)} 生效后，本句仍按旧供货说法表述，须核对后重发。",
                        doc=document.id, page=document.page, lang=document.lang,
                        layer=statement.layer, text=statement.text,
                        combo_ids=(combo_id,), substance=substance,
                        part=statement.part_spec,
                        sources=tuple(sorted({claim.source for row in rows for claim in row.claims})),
                        causes=causes,
                    ))
    for dispute in disputes:
        covers = set(document.combo_ids)
        combo_hits = tuple(
            combo_id for combo_id, status in statuses.items()
            if combo_id in covers and combo_conflicts(dispute, status)
        )
        if not combo_hits:
            continue
        if not any(statement.kind == "exclusion" and statement.absolute
                   for statement in document.statements):
            continue
        findings.append(Finding(
            code="UNRESOLVED_DISPUTE", severity=SEV_INFO,
            message="；".join(dispute.reasons) + "；异议未决前不得写成绝对声明。",
            doc=document.id, page=document.page, lang=document.lang,
            layer="short", text=document.body, combo_ids=combo_hits,
            substance=dispute.substance, sources=(dispute.source,),
            causes=(dispute.source,),
        ))
    return findings


def combo_conflicts(dispute: Dispute, status: ComboStatus) -> bool:
    """异议是否牵涉本配法所说的配件（型号必须相符，不能拿甲型的说法套乙型）。"""
    for part in status.combo.parts:
        if part.item != dispute.item:
            continue
        if dispute.type and part.type != dispute.type:
            continue
        return True
    return False


def _codes_for(statement: Statement, ingredients: list[str], productions: list[str],
               typed_scope: str | None = None) -> list[tuple[str, str, str]]:
    codes: list[tuple[str, str, str]] = []
    if statement.kind == "exclusion":
        if all(value == ST_EXCLUDED for value in ingredients) and all(
                value == ST_NO_CONTACT for value in productions):
            if typed_scope and statement.absolute:
                codes.append(("SCOPE_OVERREACH", SEV_REVISE,
                              f"该排除只写到 {typed_scope} 型，不能当作整盒或整份的无条件排除。"))
            return codes
        if ST_CONTAINS in ingredients:
            codes.append(("CONTRADICTS_EVIDENCE", SEV_REVISE,
                          "证据显示该范围明确含有此物质，不能写“不含”。"))
        elif ST_CONTACT in productions:
            codes.append(("CONTRADICTS_EVIDENCE", SEV_REVISE,
                          "证据显示生产可能接触此物质，不能写“不含”。"))
        elif statement.part_spec and all(value == ST_EXCLUDED for value in ingredients):
            # 配件级排除本身成立，但生产接触还没有资料；明细里应另写接触情况，
            # 不能只靠一句“不含”让读者以为这一面也交代了。
            codes.append(("PART_CONTACT_UNKNOWN", SEV_INFO,
                          "该配件的配料已排除此物质，但生产接触情况未说明，明细宜另句交代。"))
            return codes
        elif ST_EXCLUDED in ingredients and any(
                value != ST_EXCLUDED for value in ingredients):
            codes.append(("SCOPE_OVERREACH", SEV_REVISE,
                          "只有部分配料明确排除，不能把结论扩大到整盒或全部配法。"))
        elif ST_EXCLUDED in ingredients and any(
                value not in (ST_NO_CONTACT,) for value in productions):
            codes.append(("SCOPE_OVERREACH", SEV_REVISE,
                          "配料虽排除，但生产接触未说明，不能扩大到整盒。"))
        else:
            codes.append(("ABSOLUTE_CLAIM_UNSUPPORTED", SEV_REVISE,
                          "现有文书没有给出当前配方的明确排除，不能写绝对“不含”。"))
        if statement.historical:
            for index, (code, severity, message) in enumerate(codes):
                codes[index] = (code, severity, message + "（“原配方”只说明历史配方。）")
    elif statement.kind == "contains":
        if ST_CONTAINS in ingredients:
            return []
        if ST_CONTACT in productions:
            codes.append(("CONTACT_AS_CONTAINS", SEV_REJECT,
                          "证据只支持“可能接触”，不能写成“含有”。"))
        elif all(value == ST_EXCLUDED for value in ingredients):
            codes.append(("CONTRADICTS_EVIDENCE", SEV_REVISE,
                          "证据显示该范围明确排除此物质，不能写“含有”。"))
        else:
            codes.append(("CONTAINS_UNSUPPORTED", SEV_REVISE,
                          "现有文书没有明确该配料含有此物质。"))
    elif statement.kind == "contact":
        if ST_CONTACT in productions:
            return []
        if all(value == ST_NO_CONTACT for value in productions):
            codes.append(("CONTRADICTS_EVIDENCE", SEV_INFO,
                          "证据显示生产不接触此物质，接触声明没有依据。"))
        else:
            codes.append(("CONTACT_UNSUPPORTED", SEV_INFO,
                          "接触情况没有资料，不能写成确定的接触声明。"))
    elif statement.kind == "no_contact":
        if all(value == ST_NO_CONTACT for value in productions):
            return []
        codes.append(("NO_CONTACT_UNSUPPORTED", SEV_REVISE,
                      "生产接触情况未说明或存在接触风险，不能写“不接触”。"))
    return codes


def _check_short_vs_detail(document: CopyDoc) -> list[Finding]:
    short = [statement for statement in document.statements if statement.layer == "short"]
    detail = [statement for statement in document.statements if statement.layer == "detail"]
    findings: list[Finding] = []
    for first in short:
        if first.kind != "exclusion":
            continue
        for second in detail:
            if second.kind not in ("contains", "contact") or second.unattributed:
                continue
            if not _overlaps(first, second):
                continue
            findings.append(Finding(
                code="SHORT_DETAIL_CONTRADICTION", severity=SEV_REVISE,
                message="短说明写“不含”，同页更细的说明却写含有或可能接触，读者会读到相反意思。",
                doc=document.id, page=document.page, lang=document.lang,
                layer="short", text=first.text, combo_ids=first.combo_ids,
                substance=first.substance, part=first.part_spec,
                related_doc=document.id, related_text=second.sentence or second.text,
            ))
    return findings


def _overlaps(first: Statement, second: Statement) -> bool:
    if first.substance == CLASS_NUT or second.substance == CLASS_NUT:
        # 类别层面的“不含坚果”只有在两处指向同一对象时才互相矛盾。
        if first.part_spec and second.part_spec:
            return first.part_spec == second.part_spec
        return True
    if first.substance != second.substance:
        return False
    if first.part_spec and second.part_spec and first.part_spec != second.part_spec:
        return False
    if first.combo_ids and second.combo_ids and not set(first.combo_ids) & set(second.combo_ids):
        return False
    return True


def _check_shared_short(document: CopyDoc, statuses: dict[str, ComboStatus]) -> list[Finding]:
    short = [statement for statement in document.statements if statement.layer == "short"]
    findings: list[Finding] = []
    for statement in short:
        combo_ids = statement.combo_ids or tuple(statuses)
        if len(combo_ids) < 2:
            continue
        for substance in _expand(statement.substance, list(statuses[combo_ids[0]].substances)
                                 if combo_ids else []):
            values = {combo_id: statuses[combo_id].status(substance)
                      for combo_id in combo_ids if combo_id in statuses}
            if len(set(values.values())) > 1:
                findings.append(Finding(
                    code="SHARED_SHORT_ACROSS_OPTIONS", severity=SEV_REVISE,
                    message="这条短说明同时介绍多个配法，但各配法在此物质上的结论不同，读者切换选项后无法从短句分辨。",
                    doc=document.id, page=document.page, lang=document.lang,
                    layer="short", text=statement.text, combo_ids=tuple(combo_ids),
                    substance=substance,
                ))
    return findings


def _check_translation(document: CopyDoc, documents: list[CopyDoc],
                       statuses: dict[str, ComboStatus]) -> list[Finding]:
    source_ids = [ref for ref in document.refs if ref != document.id]
    sources = [doc for doc in documents if doc.id in source_ids and doc.lang == "zh"]
    findings: list[Finding] = []
    for source in sources:
        for statement in document.statements:
            if statement.kind == "contains":
                # 只在两层都据实说明时才按“翻译把接触写成含有”退回；英文明细
                # 完全没提接触的，用 TRANSLATION_OMITS_CONTACT 提示补译。
                matches = [
                    other for other in source.statements
                    if other.kind == "contact" and other.substance == statement.substance
                    and other.layer == statement.layer
                    and _same_target(other, statement)
                ]
                if matches and not any(
                        other.kind == "contains" and other.substance == statement.substance
                        and _same_target(other, statement)
                        for other in source.statements):
                    findings.append(Finding(
                        code="TRANSLATION_CONTACT_AS_CONTAINS", severity=SEV_REJECT,
                        message="中文原句是“可能接触”，英文写成“contains”，把接触风险升级成了配料含有，退回改写。",
                        doc=document.id, page=document.page, lang=document.lang,
                        layer=statement.layer, text=statement.text,
                        combo_ids=statement.combo_ids, substance=statement.substance,
                        sources=(source.id,), related_doc=source.id,
                        related_text=matches[0].text,
                    ))
            if statement.kind == "exclusion" and statement.absolute:
                source_absolutes = [
                    other for other in source.statements
                    if other.kind == "exclusion" and other.absolute
                    and other.substance == statement.substance
                ]
                source_parts = [
                    other for other in source.statements
                    if other.kind == "exclusion" and not other.absolute
                    and other.substance == statement.substance
                ]
                if source_parts and not source_absolutes:
                    findings.append(Finding(
                        code="TRANSLATION_SCOPE_OVERREACH", severity=SEV_REJECT,
                        message="中文只对某个配件或型号排除，英文却写成整盒排除，退回改写。",
                        doc=document.id, page=document.page, lang=document.lang,
                        layer=statement.layer, text=statement.text,
                        combo_ids=statement.combo_ids, substance=statement.substance,
                        sources=(source.id,), related_doc=source.id,
                        related_text=source_parts[0].text,
                    ))
            if statement.kind == "exclusion" and statement.part_spec is None:
                # 英文明细没有点名配件，而中文同层是“某个配件不含”：范围被放宽。
                same_layer = [
                    other for other in source.statements
                    if other.kind == "exclusion" and other.substance == statement.substance
                    and other.layer == statement.layer and other.part_spec
                ]
                other_layer_absolute = [
                    other for other in source.statements
                    if other.kind == "exclusion" and other.substance == statement.substance
                    and other.absolute
                ]
                if same_layer and not other_layer_absolute and statement.layer == "detail":
                    findings.append(Finding(
                        code="TRANSLATION_SCOPE_WIDENED", severity=SEV_REJECT,
                        message="中文只写了某个配件不含，英文没有限定配件，读者会当成整盒排除，退回改写。",
                        doc=document.id, page=document.page, lang=document.lang,
                        layer=statement.layer, text=statement.text,
                        combo_ids=statement.combo_ids, substance=statement.substance,
                        sources=(source.id,), related_doc=source.id,
                        related_text=same_layer[0].text,
                    ))
        findings.extend(_check_translation_coverage(document, source))
    return findings


def _check_translation_coverage(document: CopyDoc, source: CopyDoc) -> list[Finding]:
    """中文明细里交代了“可能接触”，英文明细如果整段不提，等于悄悄删掉了风险。"""
    findings: list[Finding] = []
    english = [statement for statement in document.statements if statement.layer == "detail"]
    for statement in source.statements:
        if statement.kind != "contact" or statement.layer != "detail":
            continue
        if not any(other.layer == "detail" and other.substance == statement.substance
                   and other.kind in ("contact", "contains") for other in english):
            findings.append(Finding(
                code="TRANSLATION_OMITS_CONTACT", severity=SEV_REVISE,
                message="中文明细交代了“可能接触”，英文明细没有对应说法，须补译。",
                doc=document.id, page=document.page, lang=document.lang,
                layer="detail", text=document.body, combo_ids=statement.combo_ids,
                substance=statement.substance, sources=(source.id,),
                related_doc=source.id, related_text=statement.text,
            ))
    return findings


def _same_target(first: Statement, second: Statement) -> bool:
    if first.part_spec and second.part_spec:
        return first.part_spec == second.part_spec
    return bool(set(first.combo_ids) & set(second.combo_ids))


def compare_copies(left: CopyDoc, right: CopyDoc,
                   layers: Iterable[str] | None = None) -> dict[str, Any]:
    """比较两份稿件的说法，供“待发 vs 实际在售”查看。"""
    wanted = set(layers) if layers is not None else set(LAYERS)

    def signature(document: CopyDoc) -> set[tuple[str, str, str]]:
        return {(statement.layer, statement.kind, statement.substance)
                for statement in document.statements
                if statement.layer in wanted}

    left_signature = signature(left)
    right_signature = signature(right)
    return {
        "left": left.id, "right": right.id,
        "only_left": sorted(left_signature - right_signature),
        "only_right": sorted(right_signature - left_signature),
        "same": sorted(left_signature & right_signature),
    }
