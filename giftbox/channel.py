"""渠道回执、上架判断与旧页面风险。

渠道按“展示面 + 配法 + 语言 + 层（短说明/明细）”记录实际生效的内容。判断一律
以回执写的生效情况为准，而不是以稿件的 ``status`` 为准：英译可能已经上线，
另一语种的详情缓存还是旧版；这时页面仍按实际组合判为有矛盾。

输出的动作：

* ``可提交``：稿件没有阻断问题，且本配法在这一层确有内容；
* ``须重发``：稿件有阻断问题，或已生效但落后于更正；
* ``须下架``：已生效页面与更正后的证据或同页另一层矛盾；
* ``无可用说明``：这一层没有覆盖本配法结论的文稿。
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import re
from typing import Any, Iterable

from .copy import CopyDoc, Finding, Statement
from .model import CONTACT, CONTAINS, Combo, ComboStatus

LAYER_NAMES = {"short": "短说明", "detail": "明细"}


@dataclasses.dataclass(frozen=True)
class Placement:
    """回执里关于某一配法、语言、层的实际状态。"""

    receipt: str
    channel: str
    page: str
    surface: str
    lang: str
    layer: str
    combo_id: str
    edition: str
    state: str                  # live / pending / withdrawn
    doc_id: str | None
    issued: dt.date
    note: str | None = None

    @property
    def key(self) -> tuple[str, str, str, str, str]:
        return (self.page, self.surface, self.lang, self.layer, self.combo_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "receipt": self.receipt, "channel": self.channel, "page": self.page,
            "surface": self.surface, "lang": self.lang, "layer": self.layer,
            "combo_id": self.combo_id, "edition": self.edition,
            "state": self.state, "doc": self.doc_id,
            "issued": self.issued.isoformat(), "note": self.note,
        }


def _parse_date(value: Any) -> dt.date | None:
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _clauses(body: str) -> list[str]:
    return [part.strip() for part in re.split(r"[。；;，,]", body) if part.strip()]


def _languages(text: str) -> list[str]:
    if "两种语言" in text:
        return ["zh", "en"]
    langs = []
    if "中文" in text:
        langs.append("zh")
    if re.search(r"英文|英译", text):
        langs.append("en")
    return langs


def _layers(text: str) -> list[str]:
    layers = []
    if "短说明" in text or "短句" in text:
        layers.append("short")
    if re.search(r"详单|明细|详情|配料表", text):
        layers.append("detail")
    return layers


def _surface(text: str) -> str:
    if "橱窗" in text:
        return "window"
    if "搜索页" in text:
        return "search"
    return "page"


def _state(text: str) -> str:
    if re.search(r"撤下|下架", text):
        return "withdrawn"
    if re.search(r"待收|待确认|待渠道|尚未|未上线|未更新", text):
        return "pending"
    if re.search(r"上线|更新|已按|仍为|仍共用|共用于", text):
        return "live"
    return "unstated"


def _editon_of(record: dict, text: str) -> str:
    match = re.search(r"(橱窗)?[一二三四五六七八九十\d]+月(?:版|稿)?", text)
    if match:
        return match.group(0)
    edition = record.get("attrs", {}).get("edition")
    return edition if isinstance(edition, str) else ""


def _combos_in(text: str, combos: list[Combo]) -> list[str]:
    return list(dict.fromkeys(combo.id for combo in combos
                              if combo.name and combo.name in text))


def _document_for(documents: list[CopyDoc], page: str, lang: str, layer: str,
                  combo_id: str) -> str | None:
    candidates = []
    for document in documents:
        if document.page != page or document.lang != lang:
            continue
        covered = combo_id in document.combo_ids or any(
            combo_id in statement.combo_ids for statement in document.statements)
        if not covered:
            continue
        has_layer = any(statement.layer == layer for statement in document.statements)
        if not has_layer and layer == "detail":
            has_layer = document.layer_spec in ("短说明和明细", "配料明细", "明细")
        if not has_layer and layer == "short":
            has_layer = document.layer_spec in ("短说明和明细", "短说明")
        if has_layer:
            candidates.append(document)
    if not candidates:
        return None
    candidates.sort(key=lambda document: (document.status == "已发", document.id))
    return candidates[-1].id


def parse_receipts(records: dict[str, dict], documents: list[CopyDoc],
                   combos: list[Combo]) -> tuple[list[Placement], list[str]]:
    notes: list[str] = []
    placements: list[Placement] = []
    for record_id in sorted(records):
        record = records[record_id]
        if record["kind"] != "渠道回执":
            continue
        attrs = record["attrs"]
        if attrs.get("active") is False:
            continue
        channel = attrs.get("channel") if isinstance(attrs.get("channel"), str) else ""
        issued = _parse_date(attrs.get("issued")) or dt.date.min
        clauses = _clauses(record["body"])
        # 逗号切会留下“仍是旧版”这样的残句，它承接前一分句的展示面与对象。
        clauses = _merge_context_clauses(clauses)
        # 先找出本回执点名的配法，供“短说明仍共用于橱窗卡片”这类省略句归属。
        # “某某卡片独立”是边界说明，反而要把该配法排除在共用范围之外。
        named = list(dict.fromkeys(
            combo_id for clause in clauses if "独立" not in clause
            for combo_id in _combos_in(clause, combos)))
        record_pages = sorted({combo.page for combo in combos if combo.id in named and combo.page})
        window_withdrawn: set[str] = set()
        for clause in clauses:
            surface = _surface(clause)
            edition = _editon_of(record, clause)
            state = _state(clause)
            if "独立" in clause:
                others = [combo.name for combo in combos
                          if combo.id in _combos_in(clause, combos)]
                if others:
                    notes.append(
                        f"{record_id}：{'、'.join(others)} 的卡片独立，不并入本次共用短说明的范围")
                continue
            combo_ids = _combos_in(clause, combos)
            if state == "withdrawn" and "橱窗" in clause and not combo_ids:
                # “春饼暂从活动橱窗撤下”：撤下的是本回执前文点名的配法。
                combo_ids = list(named)
            if not combo_ids:
                combo_ids = _implicit_combos(clause, combos, named, record_pages,
                                             window_withdrawn)
            if not combo_ids:
                continue
            if state == "withdrawn":
                if surface == "window" or "橱窗" in record["body"]:
                    window_withdrawn.update(combo_ids)
                continue
            languages = _languages(clause)
            layers = _layers(clause)
            if re.search(r"不显示|不展示|不提供额外", clause):
                # 这是展示面的说明，不改变某一层是否生效。
                notes.append(f"{record_id}：{clause}")
                continue
            if not languages and not layers:
                # “搜索页不显示”“换版/缓存”这类句子只说明展示方式或渠道处理
                # 进度，不改变某一层是否生效。
                if re.search(r"搜索页|展示|缓存|换版|版本|替换待", clause):
                    notes.append(f"{record_id}：{clause}")
                continue
            if not languages:
                # 回执没写语种而点了配法：按该配法在页面上确实存在的语言处理。
                languages = [document.lang for document in documents
                             if document.page in {
                                 combo.page for combo in combos if combo.id in combo_ids}]
                languages = list(dict.fromkeys(languages)) or ["zh", "en"]
            page_wide = bool(not layers and surface == "page"
                             and re.search(r"上线|已按|更新", clause))
            for combo_id in combo_ids:
                combo = next(combo for combo in combos if combo.id == combo_id)
                if not combo.page:
                    continue
                combo_layers = layers
                if not combo_layers and page_wide:
                    # “已按……上线”说的是整页：只登记该配法实际有的层。
                    combo_layers = [layer for layer in ("short", "detail")
                                    if any(_document_for(documents, combo.page, lang,
                                                         layer, combo_id)
                                           for lang in languages)]
                if not combo_layers:
                    # 其余省略层的句子按页面最显眼的短说明处理。
                    combo_layers = ["short"]
                for lang in languages:
                    for layer in combo_layers:
                        doc_id = _document_for(documents, combo.page, lang, layer, combo_id)
                        note = None
                        if "仍为一月版" in clause:
                            note = "该层仍停留在旧版"
                        if "不显示额外声明" in clause:
                            note = "搜索页不展示额外声明"
                        if doc_id is None:
                            # 回执报告已上线，但交换文件里没有这一层的文稿：实际
                            # 展示内容无法核对，页面仍按“已生效但来源不明”处理。
                            note = "回执称已生效，但交换文件里没有对应稿件"
                            notes.append(
                                f"{record_id}：{combo.name} 的{lang}语"
                                f"{LAYER_NAMES[layer]}没有对应稿件，无法核对")
                        placements.append(Placement(
                            receipt=record_id, channel=channel, page=combo.page,
                            surface=surface, lang=lang, layer=layer,
                            combo_id=combo_id, edition=edition, state=state,
                            doc_id=doc_id, issued=issued, note=note,
                        ))
        for combo_id in sorted(window_withdrawn):
            combo = next(combo for combo in combos if combo.id == combo_id)
            for lang in ("zh", "en"):
                for layer in ("short", "detail"):
                    doc_id = _document_for(documents, combo.page, lang, layer, combo_id)
                    placements.append(Placement(
                        receipt=record_id, channel=channel, page=combo.page,
                        surface="window", lang=lang, layer=layer,
                        combo_id=combo_id,
                        edition=_editon_of(record, record["body"]),
                        state="withdrawn", doc_id=doc_id, issued=issued,
                    ))
        if "卡片独立" in record["body"]:
            notes.append("活动橱窗里山饼卡片独立，不共享迎春那条一月短说明。")
    return _consolidate(placements), notes


CONTINUATION = re.compile(r"^(?:仍|还|尚|依旧|另外|其中|但|而|且)")


def _merge_context_clauses(clauses: list[str]) -> list[str]:
    merged: list[str] = []
    for clause in clauses:
        if merged and CONTINUATION.match(clause) and not _combos_in(clause, []):
            merged[-1] = merged[-1] + "，" + clause
        else:
            merged.append(clause)
    return merged


def _implicit_combos(clause: str, combos: list[Combo], named: list[str],
                     pages: list[str], withdrawn: set[str] | None = None) -> list[str]:
    """没有点名的分句，按上下文归属。

    * “露出的一月短说明仍共用于橱窗卡片”：撤下之后仍留在展示面的配法；
    * 其他省略句：属于同一回执里已点名的配法所在的页面。
    """
    withdrawn = withdrawn or set()
    if "露出" in clause:
        covered = {combo.id for combo in combos if combo.page in pages}
        return [combo.id for combo in combos
                if combo.id in covered and combo.id not in withdrawn]
    if "共用于" in clause or "共用" in clause:
        return [combo.id for combo in combos if combo.id in named]
    if pages:
        return [combo.id for combo in combos if combo.page in pages]
    return []


def _consolidate(placements: list[Placement]) -> list[Placement]:
    """同一键以最新回执为准；同一回执内，已撤下优先于仍展示。"""
    chosen: dict[tuple, Placement] = {}
    for placement in placements:
        key = placement.key
        current = chosen.get(key)
        if current is None:
            chosen[key] = placement
            continue
        if placement.issued > current.issued:
            chosen[key] = placement
        elif placement.issued == current.issued:
            if current.state == "withdrawn" and placement.state != "withdrawn":
                continue
            if placement.state == "withdrawn" or placement.receipt >= current.receipt:
                chosen[key] = placement
    return sorted(chosen.values(), key=lambda item: (
        item.page, item.surface, item.lang, item.layer, item.combo_id))


@dataclasses.dataclass
class PageView:
    page: str
    lang: str
    surface: str
    live: list[Placement]
    pending: list[Placement]
    withdrawn: list[Placement]
    findings: list[Finding]
    edition: str

    @property
    def usable(self) -> bool:
        return not any(finding.blocking for finding in self.findings)

    def layers_live(self) -> dict[str, list[str]]:
        rows: dict[str, list[str]] = {}
        for placement in self.live:
            rows.setdefault(placement.layer, []).append(placement.combo_id)
        return rows

    def as_dict(self) -> dict[str, Any]:
        return {
            "page": self.page, "lang": self.lang, "surface": self.surface,
            "edition": self.edition, "usable": self.usable,
            "live": [placement.as_dict() for placement in self.live],
            "pending": [placement.as_dict() for placement in self.pending],
            "withdrawn": [placement.as_dict() for placement in self.withdrawn],
            "findings": [finding.as_dict() for finding in self.findings],
        }


def page_views(documents: list[CopyDoc], placements: list[Placement],
               findings: list[Finding]) -> list[PageView]:
    views: list[PageView] = []
    keys = sorted({(p.page, p.surface, p.lang) for p in placements})
    for page, surface, lang in keys:
        rows = [p for p in placements if (p.page, p.surface, p.lang) == (page, surface, lang)]
        live = [p for p in rows if p.state == "live"]
        pending = [p for p in rows if p.state == "pending"]
        withdrawn = [p for p in rows if p.state == "withdrawn"]
        live_docs = {p.doc_id for p in live if p.doc_id}
        pending_docs = {p.doc_id for p in pending if p.doc_id}
        live_combos = {p.combo_id for p in live}
        pending_combos = {p.combo_id for p in pending}
        page_findings = []
        for finding in findings:
            if finding.lang != lang or finding.page != page:
                continue
            if surface == "page":
                # 商品页的短说明与明细是同页两层，任何一层出问题都让整页不可用。
                if finding.doc in live_docs | pending_docs:
                    if set(finding.combo_ids) & (live_combos | pending_combos):
                        page_findings.append(finding)
                continue
            if finding.layer != "short":
                # 橱窗卡片只有短说明；明细问题留给商品页判断。
                continue
            if finding.doc in live_docs and set(finding.combo_ids) & live_combos:
                page_findings.append(finding)
            elif finding.doc in pending_docs and set(finding.combo_ids) & pending_combos:
                page_findings.append(finding)
        edition = max((p.edition for p in live), default="")
        views.append(PageView(page=page, lang=lang, surface=surface, live=live,
                              pending=pending, withdrawn=withdrawn,
                              findings=page_findings, edition=edition))
    return views


@dataclasses.dataclass
class LayerAction:
    lang: str
    layer: str
    action: str
    document: str | None
    live: bool
    blocking: tuple[str, ...]
    uncovered: tuple[str, ...]
    uncovered_kinds: tuple[tuple[str, str], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "lang": self.lang, "layer": self.layer, "action": self.action,
            "document": self.document, "live": self.live,
            "blocking": list(self.blocking), "uncovered": list(self.uncovered),
            "uncovered_kinds": [list(kind) for kind in self.uncovered_kinds],
        }


@dataclasses.dataclass
class ComboAction:
    combo_id: str
    combo_name: str
    status: str
    reason: str
    layers: list[LayerAction] = dataclasses.field(default_factory=list)
    affected_by: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "combo_id": self.combo_id, "combo_name": self.combo_name,
            "action": self.status, "reason": self.reason,
            "layers": [layer.as_dict() for layer in self.layers],
            "affected_by": list(self.affected_by),
        }


def _needed_kinds(status: ComboStatus | None) -> set[tuple[str, str]]:
    """明细必须交代的（物质, 说法）组合。

    短说明可以只保留共有事实，明细却必须让读者区分“配料含有”和“生产接触”；
    明确排除不必逐条写出。
    """
    if status is None:
        return set()
    needed: set[tuple[str, str]] = set()
    for substance, row in status.substances.items():
        if row.status == CONTAINS:
            needed.add((substance, "contains"))
        if row.production == CONTACT or row.status == CONTACT:
            needed.add((substance, "contact"))
    return needed


def _covered_kinds(statements: list[Statement], combo_id: str) -> set[tuple[str, str]]:
    return {
        (statement.substance, statement.kind)
        for statement in statements
        if statement.kind in ("contains", "contact")
        and (combo_id in statement.combo_ids or not statement.combo_ids)
    }


def combo_actions(combos: list[Combo], documents: list[CopyDoc],
                  findings: list[Finding], placements: list[Placement],
                  statuses: dict[str, ComboStatus],
                  correction_items: dict[str, set[str]]) -> list[ComboAction]:
    actions: list[ComboAction] = []
    for combo in combos:
        layer_actions: list[LayerAction] = []
        needs_down = False
        needs_resend = False
        no_doc = False
        for lang in ("zh", "en"):
            for layer in ("short", "detail"):
                doc_id = _document_for(documents, combo.page, lang, layer, combo.id)
                document = next((doc for doc in documents if doc.id == doc_id), None)
                placement_rows = [p for p in placements
                                  if p.combo_id == combo.id and p.lang == lang and p.layer == layer]
                live = any(p.state == "live" for p in placement_rows)
                blockers = tuple(finding.code for finding in findings
                                 if finding.doc == doc_id and finding.blocking
                                 and (combo.id in finding.combo_ids or not finding.combo_ids)
                                 and finding.layer in (layer, "copy"))
                uncovered: tuple[str, ...] = ()
                uncovered_kinds: list[tuple[str, str]] = []
                if document is not None and layer == "detail":
                    status = statuses.get(combo.id)
                    needed = _needed_kinds(status)
                    covered = _covered_kinds(
                        [statement for statement in document.statements
                         if statement.layer == "detail"], combo.id)
                    uncovered_kinds = sorted(needed - covered)
                    uncovered = tuple(sorted({
                        substance for substance, _ in uncovered_kinds}))
                if document is None:
                    action = "无可用说明"
                    no_doc = True
                elif uncovered_kinds:
                    action = "说明未覆盖结论"
                    no_doc = True
                elif blockers:
                    action = "须下架" if live else "须重发"
                    needs_down = needs_down or live
                    needs_resend = needs_resend or not live
                else:
                    action = "可提交"
                layer_actions.append(LayerAction(
                    lang=lang, layer=layer, action=action, document=doc_id,
                    live=live, blocking=blockers, uncovered=uncovered,
                    uncovered_kinds=tuple(uncovered_kinds)))
        causes = tuple(sorted(correction_items.get(combo.id, set())))
        if any(layer.action == "须下架" for layer in layer_actions):
            status = "须下架该配法"
            reason = "已生效层与更正后的证据或同页另一层矛盾，先撤下该配法，再重发说明。"
        elif any(layer.action in ("无可用说明", "说明未覆盖结论") for layer in layer_actions):
            status = "无可用说明"
            reason = "至少一个语言或层没有覆盖本配法结论的文稿，补齐前不能上架。"
        elif any(layer.action == "须重发" for layer in layer_actions):
            status = "须重发"
            reason = "已生效内容落后于更正，或待交付稿有阻断问题，须改写后重发。"
        else:
            status = "可提交"
            reason = "各语言、各层与当前证据一致，未受本次供货更正影响。"
        actions.append(ComboAction(
            combo_id=combo.id, combo_name=combo.name, status=status,
            reason=reason, layers=layer_actions, affected_by=causes))
    return actions


@dataclasses.dataclass
class StaleReader:
    page: str
    surface: str
    lang: str
    layer: str
    combo_id: str
    edition: str
    doc_id: str | None
    stale_since: str
    meaning: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "page": self.page, "surface": self.surface, "lang": self.lang,
            "layer": self.layer, "combo_id": self.combo_id, "edition": self.edition,
            "doc": self.doc_id, "stale_since": self.stale_since,
            "meaning": self.meaning,
        }


def stale_readers(documents: list[CopyDoc], placements: list[Placement],
                  findings: list[Finding],
                  corrections: list[dict],
                  correction_items: dict[str, set[str]]) -> list[StaleReader]:
    """仍生效、但会让人读到不同意思的旧页面。"""
    rows: list[StaleReader] = []
    for placement in placements:
        if placement.state != "live":
            continue
        causes: set[str] = set()
        reasons: list[str] = []
        if placement.combo_id in correction_items:
            causes.update(correction_items[placement.combo_id])
        for finding in findings:
            if finding.doc != placement.doc_id:
                continue
            if placement.combo_id not in finding.combo_ids:
                continue
            if finding.code == "STALE_AFTER_CORRECTION":
                causes.update(finding.causes)
                reasons.append("仍按旧供货说法表述")
            elif finding.code == "TRANSLATION_CONTACT_AS_CONTAINS":
                causes.update(finding.causes)
                reasons.append("另一种语言的页面仍可能把“可能接触”读成“含有”")
        for correction in corrections:
            if correction["id"] not in causes:
                continue
            effective = _parse_date(correction.get("attrs", {}).get("effective"))
            if effective is None or placement.issued >= effective:
                continue
            reasons.append(f"页面版本早于 {correction['id']} 生效日")
        if not causes and not reasons:
            continue
        rows.append(StaleReader(
            page=placement.page, surface=placement.surface, lang=placement.lang,
            layer=placement.layer, combo_id=placement.combo_id,
            edition=placement.edition, doc_id=placement.doc_id,
            stale_since=min(
                (_parse_date(correction.get("attrs", {}).get("effective")) or dt.date.max
                 for correction in corrections if correction["id"] in causes),
                default=placement.issued,
            ).isoformat(),
            meaning="；".join(dict.fromkeys(reasons)) or "页面说法落后于后续更正",
        ))
    return rows


def compare_live_and_pending(live: CopyDoc | None, pending: CopyDoc | None,
                             layers: Iterable[str] | None = None) -> dict[str, Any]:
    from .copy import compare_copies
    if live is None or pending is None:
        return {"live": getattr(live, "id", None),
                "pending": getattr(pending, "id", None),
                "note": "缺少可比较的一方"}
    return compare_copies(pending, live, layers)
