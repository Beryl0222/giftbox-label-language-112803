"""组合年礼说明编校的对外入口。

一次读入交换文件，产出：

* ``claims`` / ``disputes``：按配料、型号、方面归集的证据与未决异议；
* ``statuses``：每个可选配法在每种物质上的结论（明确含有 / 可能接触 /
  明确排除 / 证据不够），并保留到具体配件与来源；
* ``documents``：稿件逐句的对象、层与依据；
* ``findings``：编校问题与要退回的语句；
* ``pages`` / ``actions`` / ``stale``：按实际回执判断哪些页面可用、
  哪些配法要下架或重发、哪些顾客仍会看到旧说法。
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from records import read_records

from .channel import (
    StaleReader, combo_actions, page_views, parse_receipts, stale_readers,
)
from .copy import CopyDoc, Finding, analyse_documents, parse_documents
from .extract import apply_replacements, extract_claims, rule_substances
from .model import Claim, ComboStatus
from .resolve import build_books, combos, history_for_part, resolve_combos


class Editing:
    """一份交换文件编校后的完整结果。"""

    def __init__(self, records: dict[str, dict], as_of: dt.date | None = None):
        self.records = records
        self.substances = rule_substances(records)
        self.claims, self.disputes = extract_claims(records)
        self.active_claims = apply_replacements(self.claims, as_of)
        self.books = build_books(records)
        self.combos = combos(records, self.books)
        self.statuses, self.as_of, _ = resolve_combos(
            records, self.active_claims, self.disputes, as_of)
        self.status_by_combo: dict[str, ComboStatus] = {
            status.combo.id: status for status in self.statuses}
        self.documents = parse_documents(records, self.combos, self.books, self.substances)
        self.correction_items = self._correction_items()
        self.findings = analyse_documents(
            self.documents, self.status_by_combo, self.active_claims,
            self.disputes, self.correction_items)
        self.placements, self.channel_notes = parse_receipts(
            records, self.documents, self.combos)
        self.pages = page_views(self.documents, self.placements, self.findings)
        self.actions = combo_actions(
            self.combos, self.documents, self.findings, self.placements,
            self.status_by_combo, self.correction_items)
        self.stale = stale_readers(
            self.documents, self.placements, self.findings,
            self._corrections(), self.correction_items)

    # -- 查询 -------------------------------------------------------------

    def _corrections(self) -> list[dict]:
        return [record for record in self.records.values() if record["kind"] == "更正通知"]

    def _correction_items(self) -> dict[str, set[str]]:
        """更正牵涉哪些配法、哪些配件（型号要相符，且评估日已生效）。"""
        from .extract import parse_date
        affected: dict[str, set[str]] = {}
        correction_by_ref = {}
        for record in self._corrections():
            effective = parse_date(record.get("attrs", {}).get("effective"))
            if effective is not None and effective > self.as_of:
                # 回溯旧页面时，尚未生效的更正不算它已经影响过这些配法。
                continue
            for ref in record.get("refs", []):
                if isinstance(ref, str):
                    correction_by_ref.setdefault(ref, record["id"])
        for combo in self.combos:
            for part in combo.parts:
                for book in self.books:
                    if book.item != part.item or book.supplier != part.supplier:
                        continue
                    if part.type and book.types and part.type not in book.types:
                        continue
                    source = correction_by_ref.get(book.id)
                    if source:
                        affected.setdefault(combo.id, set()).add(source)
        return affected

    def document(self, doc_id: str) -> CopyDoc | None:
        return next((document for document in self.documents if document.id == doc_id), None)

    def findings_for(self, doc_id: str, layers: tuple[str, ...] | None = None,
                     severities: tuple[str, ...] | None = None) -> list[Finding]:
        return [
            finding for finding in self.findings
            if finding.doc == doc_id
            and (layers is None or finding.layer in layers)
            and (severities is None or finding.severity in severities)
        ]

    def citations(self, combo_id: str) -> dict[str, Any]:
        from .citations import citations_for
        status = self.status(combo_id)
        return {
            "combo_id": combo_id,
            "combo_name": status.combo.name,
            "as_of": self.as_of.isoformat(),
            "substances": {
                substance: citations_for(status, substance)
                for substance in self.substances
            },
            "history": [self._claim_summary(claim) for claim in self.history(combo_id)],
        }

    @staticmethod
    def _claim_summary(claim: Claim) -> dict[str, Any]:
        from .citations import claim_entry
        return claim_entry(claim)

    def status(self, combo_id: str) -> ComboStatus:
        return self.status_by_combo[combo_id]

    def history(self, combo_id: str) -> list[Claim]:
        combo = next(combo for combo in self.combos if combo.id == combo_id)
        rows: list[Claim] = []
        for part in combo.parts:
            rows.extend(history_for_part(part, self.claims, self.books))
        return sorted(rows, key=lambda claim: (claim.item, claim.effective, claim.source))

    def history_doc(self, combo_id: str) -> dict[str, Any]:
        """按生效日期列出与本配法有关的所有声明，包括已被更正替换的旧说法。"""
        replaced = {
            target for claim in self.claims
            if claim.effective <= self.as_of
            for target in claim.replaces
        }
        rows = []
        for claim in self.history(combo_id):
            entry = self._claim_summary(claim)
            entry["superseded"] = claim.source in replaced
            rows.append(entry)
        return {
            "combo_id": combo_id,
            "entries": rows,
            "disputes": [dispute.as_dict() for dispute in self.disputes
                         if combo_id in {
                             status.combo.id for status in self.statuses
                             if dispute.item in {part.item for part in status.combo.parts}
                             and (not dispute.type or any(
                                 part.type == dispute.type for part in status.combo.parts))}],
        }

    def copy_comparison(self, page: str, lang: str,
                        left_doc: str | None = None,
                        right_doc: str | None = None,
                        layers: tuple[str, ...] | None = None) -> dict[str, Any]:
        """比较某语言页面“待发”与“实际在售”的说法。"""
        from .channel import compare_live_and_pending
        docs = [document for document in self.documents
                if document.page == page and document.lang == lang]
        live_ids = {placement.doc_id for placement in self.placements
                    if placement.page == page and placement.lang == lang
                    and placement.state == "live"}
        if left_doc is None or right_doc is None:
            live_doc = next((doc for doc in docs if doc.id in live_ids), None)
            pending_doc = next((doc for doc in docs if doc.status == "待交付"), None)
            if pending_doc is None and docs:
                pending_doc = docs[-1]
            left_doc = left_doc or (pending_doc.id if pending_doc else None)
            right_doc = right_doc or (live_doc.id if live_doc else None)
        left = self.document(left_doc) if left_doc else None
        right = self.document(right_doc) if right_doc else None
        return compare_live_and_pending(right, left, layers)

    def stale_on(self, page: str | None = None, lang: str | None = None) -> list[StaleReader]:
        return [
            reader for reader in self.stale
            if (page is None or reader.page == page)
            and (lang is None or reader.lang == lang)
        ]

    # -- 输出 -------------------------------------------------------------

    def report(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "substances": self.substances,
            "combos": [status.as_dict() for status in self.statuses],
            "documents": [self._document_report(document) for document in self.documents],
            "pages": [view.as_dict() for view in self.pages],
            "actions": [action.as_dict() for action in self.actions],
            "stale_readers": [reader.as_dict() for reader in self.stale],
            "disputes": [dispute.as_dict() for dispute in self.disputes],
            "channel_notes": self.channel_notes,
        }

    def _document_report(self, document: CopyDoc) -> dict[str, Any]:
        findings = self.findings_for(document.id)
        return {
            "id": document.id, "page": document.page, "lang": document.lang,
            "status": document.status, "layer": document.layer_spec,
            "combo_ids": list(document.combo_ids),
            "statements": [statement.as_dict() for statement in document.statements],
            "findings": [finding.as_dict() for finding in findings],
            "deliverable": not any(finding.blocking for finding in findings),
        }


def load(path: str | Path, as_of: dt.date | None = None) -> Editing:
    return Editing(read_records(Path(path)), as_of=as_of)
