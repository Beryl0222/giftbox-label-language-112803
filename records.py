"""读取资料交换文件，保留提供方的原始字面。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def read_records(path: Path) -> dict[str, dict]:
    records = {}
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"第 {number} 行不是有效的 JSON") from error
            if not isinstance(record, dict):
                raise ValueError(f"第 {number} 行需要 JSON 对象")
            for key in ("id", "kind", "body"):
                if not isinstance(record.get(key), str) or not record[key].strip():
                    raise ValueError(f"第 {number} 行缺少文本字段 {key}")
            refs = record.get("refs", [])
            if not isinstance(refs, list) or not all(isinstance(ref, str) and ref for ref in refs):
                raise ValueError(f"第 {number} 行的 refs 需要记录编号数组")
            if not isinstance(record.get("attrs", {}), dict):
                raise ValueError(f"第 {number} 行的 attrs 需要 JSON 对象")
            key = record["id"]
            if key in records:
                raise ValueError(f"第 {number} 行重复使用了记录编号 {key}")
            records[key] = record
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description="核对文本资料交换文件")
    parser.add_argument("file", type=Path, help="UTF-8 JSONL 资料文件")
    parser.add_argument("--record", help="查看指定编号的原始记录")
    args = parser.parse_args()
    try:
        records = read_records(args.file)
        if args.record is not None:
            if args.record not in records:
                parser.error(f"未找到记录 {args.record}")
            output = records[args.record]
        else:
            kinds = {}
            for record in records.values():
                kind = record["kind"]
                kinds[kind] = kinds.get(kind, 0) + 1
            output = {"记录数": len(records), "资料种类": kinds}
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
