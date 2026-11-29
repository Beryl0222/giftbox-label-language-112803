"""命令行：读交换文件，输出编校结果或按配法、页面查询。

用法::

    python3 -m giftbox materials/desk.jsonl
    python3 -m giftbox materials/desk.jsonl --combo X02
    python3 -m giftbox materials/desk.jsonl --doc T01
    python3 -m giftbox materials/desk.jsonl --page 迎春商品页 --lang en
    python3 -m giftbox materials/desk.jsonl --history X01
    python3 -m giftbox materials/desk.jsonl --compare 迎春商品页 --lang en
    python3 -m giftbox materials/desk.jsonl --as-of 2026-01-25

输出为 UTF-8 JSON，便于编辑与渠道对照。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from . import Editing, load


def _date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("日期格式须为 YYYY-MM-DD") from error


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="组合装说明编校")
    parser.add_argument("file", type=Path, help="UTF-8 JSONL 资料文件")
    parser.add_argument("--combo", help="只看某个配法及其依据")
    parser.add_argument("--doc", help="只看某份中文/英文稿")
    parser.add_argument("--page", help="只看某个页面")
    parser.add_argument("--lang", choices=["zh", "en"], help="限制语种")
    parser.add_argument("--history", metavar="COMBO", help="列出配法的声明与更替")
    parser.add_argument("--compare", metavar="PAGE", help="比较某语言页面待发与在售说法")
    parser.add_argument("--as-of", type=_date, help="按营业日期评估（YYYY-MM-DD）")
    parser.add_argument("--compact", action="store_true", help="紧凑 JSON")
    args = parser.parse_args(argv)

    try:
        editing = load(args.file, as_of=args.as_of)
    except (OSError, ValueError) as error:
        parser.error(str(error))
        return

    output = _select(editing, args, parser)
    print(json.dumps(output, ensure_ascii=False,
                     indent=None if args.compact else 2,
                     separators=(",", ": ") if args.compact else None))


def _select(editing: Editing, args: argparse.Namespace, parser: argparse.ArgumentParser):
    if args.history:
        if args.history not in editing.status_by_combo:
            parser.error(f"未找到配法 {args.history}")
        return editing.history_doc(args.history)
    if args.compare:
        pages = {placement.page for placement in editing.placements}
        if args.compare not in pages:
            parser.error(f"未找到页面 {args.compare}")
        return editing.copy_comparison(args.compare, args.lang or "zh")
    if args.combo:
        if args.combo not in editing.status_by_combo:
            parser.error(f"未找到配法 {args.combo}")
        action = next(item for item in editing.actions if item.combo_id == args.combo)
        return {
            "status": editing.status(args.combo).as_dict(),
            "citations": editing.citations(args.combo),
            "action": action.as_dict(),
        }
    if args.doc:
        document = editing.document(args.doc)
        if document is None:
            parser.error(f"未找到稿件 {args.doc}")
        return editing._document_report(document)
    report = editing.report()
    if args.page:
        report["pages"] = [view for view in report["pages"] if view["page"] == args.page]
        if not report["pages"]:
            parser.error(f"未找到页面 {args.page}")
    if args.lang:
        report["pages"] = [view for view in report["pages"] if view["lang"] == args.lang]
        report["actions"] = [
            {**action, "layers": [layer for layer in action["layers"]
                                  if layer["lang"] == args.lang]}
            for action in report["actions"]
        ]
        report["documents"] = [doc for doc in report["documents"] if doc["lang"] == args.lang]
        report["stale_readers"] = [
            reader for reader in report["stale_readers"] if reader["lang"] == args.lang]
    return report


if __name__ == "__main__":
    main()
