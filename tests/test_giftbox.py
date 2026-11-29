"""组合装说明编校的行为检查。"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from giftbox import Editing, load
from giftbox.model import (
    CONTACT, CONTAINS, EXCLUDED, INSUFFICIENT, ST_CONTACT, ST_CONTAINS,
    ST_EXCLUDED, ST_NO_CONTACT, ST_UNKNOWN,
)

ROOT = Path(__file__).resolve().parents[1]
DESK = ROOT / "materials" / "desk.jsonl"


def claims_for(editing: Editing, source: str):
    return [claim for claim in editing.claims if claim.source == source]


class ExtractionTest(unittest.TestCase):
    def setUp(self):
        self.editing = load(DESK)

    def test_original_formula_is_not_current_exclusion(self):
        p01 = claims_for(self.editing, "P01")
        ingredient = [claim for claim in p01 if claim.aspect == "ingredient"]
        self.assertTrue(ingredient)
        for claim in ingredient:
            self.assertEqual(claim.status, ST_UNKNOWN)
            self.assertEqual(claim.qualifier, "original-formula")
        production = [claim for claim in p01 if claim.aspect == "production"]
        self.assertEqual({(claim.substance, claim.status) for claim in production},
                         {("杏仁", ST_CONTACT)})

    def test_table_note_only_covers_its_type(self):
        p03 = [claim for claim in claims_for(self.editing, "P03")]
        by_type = {}
        for claim in p03:
            by_type.setdefault(claim.type, []).append(claim)
        self.assertIn("甲", by_type)
        self.assertIn("乙", by_type)
        jia = {(claim.substance, claim.status) for claim in by_type["甲"]}
        self.assertIn(("腰果", ST_EXCLUDED), jia)
        self.assertNotIn(("腰果", ST_CONTAINS), jia)
        yi = {(claim.substance, claim.status) for claim in by_type["乙"]}
        self.assertIn(("腰果", ST_CONTAINS), yi)
        self.assertNotIn(("杏仁", ST_EXCLUDED), yi)

    def test_missing_contact_is_unknown_not_excluded(self):
        p03 = claims_for(self.editing, "P03")
        production = [claim for claim in p03
                      if claim.type == "甲" and claim.aspect == "production"]
        self.assertTrue(production)
        self.assertEqual({claim.status for claim in production}, {ST_UNKNOWN})

    def test_ingredient_list_means_contains(self):
        p02 = claims_for(self.editing, "P02")
        ingredient = [claim for claim in p02 if claim.aspect == "ingredient"]
        self.assertEqual({(claim.substance, claim.status) for claim in ingredient},
                         {("杏仁", ST_CONTAINS)})

    def test_correction_replaces_only_named_aspect(self):
        c01 = claims_for(self.editing, "C01")
        self.assertEqual(c01[0].replaces, ("P01",))
        self.assertEqual(c01[0].replaced_aspects, frozenset({"ingredient"}))
        active = self.editing.active_claims
        old = [claim for claim in active if claim.source == "P01" and claim.aspect == "ingredient"]
        self.assertEqual(old, [])
        kept = [claim for claim in active if claim.source == "P01" and claim.aspect == "production"]
        self.assertEqual(len(kept), 1)

    def test_transcript_is_a_dispute_not_a_claim(self):
        self.assertFalse([claim for claim in self.editing.claims if claim.source == "C02"])
        disputes = [dispute for dispute in self.editing.disputes if dispute.source == "C02"]
        self.assertTrue(disputes)
        self.assertEqual({dispute.type for dispute in disputes}, {"甲", "乙"})
        for dispute in disputes:
            self.assertIn("仅有转述，缺书面依据", dispute.reasons)


class ResolutionTest(unittest.TestCase):
    def setUp(self):
        self.editing = load(DESK)

    def test_each_option_has_its_own_conclusion(self):
        spring = self.editing.status("X01")
        cake = self.editing.status("X02")
        mountain = self.editing.status("X03")
        self.assertEqual(spring.status("杏仁"), CONTAINS)
        self.assertEqual(spring.substances["杏仁"].ingredient, ST_CONTAINS)
        self.assertEqual(spring.substances["杏仁"].production, ST_CONTACT)
        self.assertEqual(cake.status("杏仁"), CONTAINS)
        self.assertEqual(mountain.status("腰果"), CONTAINS)
        self.assertEqual(mountain.substances["杏仁"].ingredient, ST_CONTAINS)
        self.assertEqual(mountain.substances["杏仁"].production, ST_UNKNOWN)

    def test_uncovered_substance_stays_insufficient(self):
        spring = self.editing.status("X01")
        self.assertEqual(spring.status("腰果"), INSUFFICIENT)
        note = "、".join(spring.substances["腰果"].notes)
        self.assertTrue(note)

    def test_per_part_evidence_is_kept(self):
        spring = self.editing.status("X01")
        parts = {row.part.spec: row for row in spring.substances["杏仁"].parts}
        self.assertEqual(parts["晨禾/JA-1"].ingredient, ST_CONTAINS)
        self.assertEqual(parts["溪竹/FR-1"].ingredient, ST_EXCLUDED)
        self.assertEqual(parts["溪竹/FR-1"].production, ST_NO_CONTACT)

    def test_type_level_exclusion_is_not_whole_item(self):
        cake = self.editing.status("X02")
        part = next(row for row in cake.substances["杏仁"].parts
                    if row.part.spec == "松桥/CB-0:甲")
        self.assertEqual(part.ingredient, ST_EXCLUDED)
        self.assertEqual(part.production, ST_UNKNOWN)

    def test_timeline_respects_effective_date(self):
        before = load(DESK, as_of=dt.date(2026, 1, 25))
        after = load(DESK, as_of=dt.date(2026, 2, 5))
        # 一月时 JA-1 的“原配方未加”不能当作当前配方的排除，配料面仍是未知；
        # 但同月的生产接触声明已生效，所以整盒仍显示“可能接触”。
        self.assertEqual(before.status("X01").substances["杏仁"].ingredient, ST_UNKNOWN)
        self.assertEqual(before.status("X01").status("杏仁"), CONTACT)
        self.assertEqual(before.status("X01").substances["杏仁"].production, ST_CONTACT)
        self.assertEqual(after.status("X01").status("杏仁"), CONTAINS)
        self.assertEqual(after.status("X01").substances["杏仁"].ingredient, ST_CONTAINS)


class CopyTest(unittest.TestCase):
    def setUp(self):
        self.editing = load(DESK)

    def codes(self, doc_id, layer=None, severity=None):
        return {finding.code for finding in self.editing.findings
                if finding.doc == doc_id
                and (layer is None or finding.layer == layer)
                and (severity is None or finding.severity == severity)}

    def test_short_claim_contradicts_detail_on_same_page(self):
        self.assertIn("SHORT_DETAIL_CONTRADICTION", self.codes("Z01", "short"))
        finding = next(finding for finding in self.editing.findings
                       if finding.code == "SHORT_DETAIL_CONTRADICTION")
        self.assertEqual(finding.text, "全盒不含坚果")
        self.assertIn("春鲜含杏酱", finding.related_text)

    def test_absolute_claim_checked_against_each_option(self):
        findings = [finding for finding in self.editing.findings
                    if finding.code == "CONTRADICTS_EVIDENCE" and finding.doc == "Z01"]
        self.assertEqual({finding.combo_ids for finding in findings},
                         {("X01",), ("X02",)})

    def test_translation_contact_to_contains_is_rejected(self):
        rejected = [finding for finding in self.editing.findings
                    if finding.severity == "退回"]
        self.assertEqual([(finding.doc, finding.code) for finding in rejected],
                         [("T01", "TRANSLATION_CONTACT_AS_CONTAINS")])
        finding = rejected[0]
        self.assertEqual(finding.text, "Spring Fruit contains almonds.")
        self.assertIn("可能接触", finding.related_text)

    def test_scope_overreach_flagged_on_absolute_wording(self):
        self.assertIn("SCOPE_OVERREACH", self.codes("Z01", "short"))
        self.assertIn("SCOPE_OVERREACH", self.codes("T01", "short"))

    def test_good_copy_stays_deliverable(self):
        self.assertTrue(self.editing._document_report(self.editing.document("T02"))["deliverable"])
        self.assertTrue(self.editing._document_report(self.editing.document("Z02"))["deliverable"])


class ChannelTest(unittest.TestCase):
    def setUp(self):
        self.editing = load(DESK)

    def action(self, combo_id):
        return next(action for action in self.editing.actions if action.combo_id == combo_id)

    def test_english_live_detail_counts_even_if_chinese_cache_is_old(self):
        live = [placement for placement in self.editing.placements
                if placement.page == "迎春商品页" and placement.surface == "page"
                and placement.lang == "en" and placement.layer == "detail"
                and placement.combo_id == "X01"]
        self.assertTrue(live)
        self.assertEqual(live[0].state, "live")
        self.assertEqual(live[0].edition, "二月")

    def test_pending_english_detail_is_not_live(self):
        english = {placement.combo_id: placement
                   for placement in self.editing.placements
                   if placement.page == "迎春商品页" and placement.surface == "page"
                   and placement.lang == "en" and placement.layer == "detail"}
        self.assertEqual(english["X02"].state, "pending")

    def test_live_pages_with_contradiction_are_unusable(self):
        views = {(view.page, view.surface, view.lang): view for view in self.editing.pages}
        self.assertFalse(views[("迎春商品页", "page", "en")].usable)
        self.assertFalse(views[("迎春商品页", "page", "zh")].usable)
        self.assertTrue(views[("山居商品页", "page", "en")].usable)

    def test_untouched_option_keeps_working(self):
        self.assertEqual(self.action("X03").status, "无可用说明")
        detail = {(layer.lang, layer.layer): layer for layer in self.action("X03").layers}
        self.assertEqual(detail[("zh", "detail")].action, "可提交")
        self.assertEqual(detail[("en", "detail")].action, "可提交")

    def test_corrected_option_requires_takedown(self):
        self.assertEqual(self.action("X01").status, "须下架该配法")
        self.assertIn("C01", self.action("X01").affected_by)
        self.assertIn("C01", self.action("X02").affected_by)

    def test_stale_readers_point_at_old_copy(self):
        stale = {(reader.page, reader.lang, reader.layer, reader.combo_id)
                 for reader in self.editing.stale}
        self.assertIn(("迎春商品页", "zh", "short", "X01"), stale)
        self.assertIn(("迎春商品页", "en", "detail", "X01"), stale)
        self.assertNotIn(("山居商品页", "en", "detail", "X03"), stale)

    def test_window_withdrawal_leaves_shared_short_in_place(self):
        window = {(placement.lang, placement.combo_id): placement
                  for placement in self.editing.placements
                  if placement.surface == "window" and placement.page == "迎春商品页"}
        self.assertEqual(window[("zh", "X02")].state, "withdrawn")
        self.assertEqual(window[("zh", "X01")].state, "live")
        self.assertTrue(any("独立" in note for note in self.editing.channel_notes))


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        self.editing = load(DESK)

    def test_pending_and_live_copy_can_be_compared(self):
        result = self.editing.copy_comparison("迎春商品页", "en")
        self.assertEqual(result["left"], "T01")
        self.assertEqual(result["right"], "T01")
        self.assertIn(("short", "exclusion", "坚果"), result["same"])

    def test_layers_can_be_compared_separately(self):
        result = self.editing.copy_comparison("迎春商品页", "en", layers=("detail",))
        self.assertIn(("detail", "contains", "杏仁"), result["same"])
        self.assertNotIn(("short", "exclusion", "坚果"), result["same"])


class SameNameSupplierTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "desk.jsonl"
        rows = [
            {"id": "A1", "kind": "供应商配料书", "body": "晨禾杏酱。配料杏。",
             "attrs": {"supplier": "晨禾", "item": "JA-1", "effective": "2026-01-01"}},
            {"id": "A2", "kind": "供应商配料书", "body": "柳岸杏酱。配料杏、杏仁。",
             "attrs": {"supplier": "柳岸", "item": "JA-2", "effective": "2026-01-01"}},
            {"id": "RULE", "kind": "说明口径", "body": "目录。",
             "attrs": {"substances": ["杏仁"]}},
            {"id": "K1", "kind": "配法", "body": "双杏礼盒，配杏酱。",
             "refs": ["A1", "A2"], "attrs": {"combo": "双杏", "page": "双杏页",
                                              "parts": ["杏酱"]}},
            {"id": "K2", "kind": "配法", "body": "晨杏礼盒，配晨禾杏酱。",
             "refs": ["A1"], "attrs": {"combo": "晨杏", "page": "晨杏页",
                                        "parts": ["晨禾/JA-1"]}},
        ]
        with self.path.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.editing = load(self.path)

    def test_ambiguous_name_is_not_resolved_by_guess(self):
        status = self.editing.status("K1")
        self.assertEqual(status.status("杏仁"), INSUFFICIENT)
        self.assertTrue(any("须先确定实际所用文书" in note
                            for note in status.substances["杏仁"].notes))

    def test_named_document_is_used(self):
        status = self.editing.status("K2")
        self.assertEqual(status.substances["杏仁"].ingredient, ST_UNKNOWN)

    def test_report_is_json_serialisable(self):
        report = self.editing.report()
        json.dumps(report, ensure_ascii=False)
        self.assertIn("actions", report)


class SampleScenarioTest(unittest.TestCase):
    """合成演练场景：同名产品、只换一份文书的更正、表注型号、共用橱窗短说明。"""

    @classmethod
    def setUpClass(cls):
        import sys
        sys.path.insert(0, str(ROOT / "examples"))
        from sample_desk import RECORDS
        from giftbox import Editing
        cls.editing = Editing({row["id"]: row for row in RECORDS})

    def test_ambiguous_product_name_keeps_evidence_open(self):
        status = self.editing.status("K3")
        notes = " ".join(status.substances["杏仁"].notes)
        self.assertIn("须先确定实际所用文书", notes)
        ambiguous = next(part for part in status.combo.parts if part.candidates)
        self.assertIsNone(ambiguous.supplier)
        self.assertEqual(status.status("腰果"), INSUFFICIENT)

    def test_omitted_object_is_a_dispute(self):
        sources = {dispute.source for dispute in self.editing.disputes}
        self.assertNotIn("B4", sources)
        self.assertIn("S9", sources)

    def test_shared_short_is_checked_after_window_withdrawal(self):
        window = {(placement.lang, placement.combo_id): placement
                  for placement in self.editing.placements
                  if placement.page == "北礼商品页" and placement.surface == "window"}
        self.assertEqual(window[("zh", "K1")], window.get(("zh", "K1")))
        self.assertTrue(any("独立" in note for note in self.editing.channel_notes))

    def test_layer_specific_actions(self):
        action = next(item for item in self.editing.actions if item.combo_id == "K1")
        layers = {(layer.lang, layer.layer): layer.action for layer in action.layers}
        self.assertEqual(layers[("zh", "short")], "须下架")
        self.assertEqual(layers[("zh", "detail")], "可提交")
        self.assertEqual(action.status, "须下架该配法")

    def test_report_serialisable(self):
        json.dumps(self.editing.report(), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
