"""合成演练场景。

覆盖交换资料里的几类边界：

* ``B4`` 用“上述两份酱”省略对象，本记录只有一份酱，否定对象无法确定；
* ``B3`` 只用表注交代各型，细型的生产接触没有资料；
* ``K3`` 只写品名“杏酱”，对应北岭、南溪两条不同原料号；
* ``C9`` 只更正北岭的生产接触，不影响南溪；
* ``D2`` 把“可能接触”译成 contains，``D4`` 是可用明细。
"""
from __future__ import annotations

import json


def record(id, kind, body, refs=None, **attrs):
    return {"id": id, "kind": kind, "body": body, "refs": refs or [], "attrs": attrs}


RECORDS = [
    record("B1", "供应商配料书", "北岭杏酱。配料杏、糖。与含杏仁产品共线，可能接触。",
           supplier="北岭", item="JA-9", effective="2026-03-01"),
    record("B2", "供应商配料书", "南溪杏酱。配料杏、糖、杏仁碎。",
           supplier="南溪", item="JA-8", effective="2026-03-01"),
    record("B3", "供应商配料书", "东湾果饼原配料见表。表下注：粗型含腰果，细型不含坚果；细型生产接触情况未提供。",
           supplier="东湾", item="CB-9", effective="2026-03-01", types=["粗", "细"]),
    record("B4", "供应商配料书", "西岭果酱。上述两份酱不含坚果，本酱包装线也不接触。",
           supplier="西岭", item="JA-7", effective="2026-03-01"),
    record("RULE9", "说明口径", "合成目录中的坚果范围为杏仁、腰果。", substances=["杏仁", "腰果"]),
    record("C9", "更正通知",
           "北岭杏酱 JA-9 自三月供货起生产线改为与腰果共线。仅更正北岭该品的生产接触，非南溪材料。",
           ["B1"], effective="2026-03-10", supplier="北岭", replaces=["B1"]),
    record("S9", "供应商说明", "东湾经销员说这批果饼都不含坚果，未指明型号。",
           ["B3"], effective="2026-03-11", supplier="东湾"),
    record("K1", "配法", "北礼 果饼款，用北岭杏酱和东湾粗型果饼。",
           ["B1", "B3"], combo="北礼", parts=["JA-9", "CB-9:粗"]),
    record("K2", "配法", "春杏 果酱款，用北岭杏酱和西岭果酱。",
           ["B1", "B4"], combo="春杏", parts=["JA-9", "JA-7"]),
    record("K3", "配法", "双杏组合，配杏酱与南溪杏酱。",
           ["B1", "B2"], combo="双杏", parts=["杏酱", "JA-8"]),
    record("D1", "中文稿",
           "短说明：本礼盒不含腰果。明细：北礼的果饼为东湾粗型，含有腰果；北岭杏酱生产线可能接触杏仁。",
           ["K1"], page="北礼商品页", lang="zh", layer="短说明和明细", status="已发"),
    record("D2", "英文稿",
           "Short: the North Gift box is cashew-free. Details: the East Bay coarse cake contains cashews; "
           "the North Ridge apricot jam may contain almonds.",
           ["D1", "K1"], page="北礼商品页", lang="en", layer="短说明和明细", status="待交付"),
    record("D3", "中文稿",
           "春杏由北岭杏酱和西岭果酱组成。北岭杏酱生产线可能接触杏仁与腰果；"
           "西岭果酱不含本计划列举的坚果，包装线不接触。",
           ["K2"], page="春杏商品页", lang="zh", layer="配料明细", status="已发"),
    record("D4", "英文稿",
           "The Spring Apricot option contains apricot jam and West Ridge jam. The North Ridge jam line may "
           "also handle almonds and cashews; the West Ridge jam contains none of the listed nuts and its "
           "packing line does not touch them.",
           ["D3", "K2"], page="春杏商品页", lang="en", layer="配料明细", status="待交付"),
    record("R1", "渠道回执", "北礼已按中文页上线，春杏中文明细已上线，英文待渠道确认。",
           ["D1", "D3"], issued="2026-03-05", channel="礼属网", edition="三月", active=True),
    record("R2", "渠道回执", "北礼英文短说明已上线，中文明细仍为一月版。",
           ["D1", "D2", "K1", "C9"], issued="2026-03-12", channel="礼属网",
           edition="三月二版", active=True),
    record("R3", "渠道回执", "北礼暂从活动橱窗撤下，露出的一月短说明仍共用于橱窗卡片；春杏卡片独立。",
           ["D1", "K1", "K2"], issued="2026-03-13", channel="礼属网",
           edition="橱窗三月", active=True),
]


def write(path) -> None:
    with open(path, "w", encoding="utf-8") as stream:
        for row in RECORDS:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    import sys
    write(sys.argv[1])
