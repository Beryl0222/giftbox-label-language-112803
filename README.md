# 组合年礼的说明编校

业务资料由各方以本地交换文件提交。资料中的组织、人名和事件为合成内容。Python 3.11.2 可直接读取，使用标准库。

## 文本交换

`materials/desk.jsonl` 使用 UTF-8，每行是一条记录。`id` 是本套资料中的唯一编号，`kind` 与 `body` 保留提供者的类别与正文，`refs` 是提供者给出的关联编号，未必已经确认含义或归属。`attrs` 是随正文交来的元数据。输入顺序不代表生效或发生顺序。

配料书里的 item 是供应商原料号，types 枚举一份配料书里的型号。配法的 parts 指向原料号，冒号后可以带型号。零售稿的 layer 说明所覆盖的页面位置。渠道回执报告实际生效的版本，供应商文书的 effective 使用营业日期。名称与成分全为合成资料。

## 读档

```sh
python3 records.py materials/desk.jsonl
python3 records.py materials/desk.jsonl --record T01
python3 -m unittest discover -s tests -v
```

读档输出资料分布或指定记录的原内容。检查涵盖资料引用、编码保真及交换文件内的编号冲突。
