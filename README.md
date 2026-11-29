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

## 编校

```sh
python3 -m giftbox materials/desk.jsonl                       # 完整编校报告
python3 -m giftbox materials/desk.jsonl --combo X02            # 某配法的结论、依据与动作
python3 -m giftbox materials/desk.jsonl --doc T01              # 某份稿件的逐句对象与问题
python3 -m giftbox materials/desk.jsonl --history X01          # 声明沿革与已被替换的旧说法
python3 -m giftbox materials/desk.jsonl --page 迎春商品页 --lang en
python3 -m giftbox materials/desk.jsonl --compare 迎春商品页 --lang en
python3 -m giftbox materials/desk.jsonl --as-of 2026-01-25     # 按营业日期回溯
```

输出为 UTF-8 JSON。`--as-of` 按营业日期决定哪些更正已经生效，用来复原旧页
面当时该依据哪份文书。

### 证据归集

每条供应商说法落到“供应商 + 原料号 + 型号 + 方面（配料/生产接触）+ 物质”，
并保留来源与生效日期（`giftbox/extract.py`）。几类容易混淆的写法分开处理：

* “原配方未加坚果”只说明历史配方，当前配料记为未知，不当成排除；
* 表注“甲型不含坚果，乙型含腰果”只落到对应型号；
* “其他坚果接触情况未提交”记为未知，绝不升级成排除；
* “配料杏、糖、杏仁碎”里的杏仁碎即配料含有杏仁；
* 经销员转述、“这批都不含”却未说明型号的，记为未决异议
  （`Dispute`），不进入结论；
* 更正文书只替换它写明的供应商、原料号、型号与方面；新文书没再提到的
  物质保持未知，不会沿用旧结论。

同名产品来自两个供应商、配方只写品名时，先落到候选文书；候选多于一条就
不猜，结论保持“证据不够”并说明需要确定实际所用文书。

### 按配法汇总

`giftbox/resolve.py` 按配法的 parts 取型号相容、评估日已生效的声明，逐配件
给出配料面与生产接触面，再由两层合成读者结论：

| 情况 | 结论 |
| --- | --- |
| 任一配件配料明确含有 | 明确含有 |
| 无配料含有、任一配件生产可能接触 | 可能接触 |
| 所有配件配料排除且生产不接触 | 明确排除 |
| 其余（含未说明、型号不对应） | 证据不够 |

短说明允许只保留各配法共有的硬事实；明细必须把“含有”和“可能接触”分开写到，
所以某个配法“明确含有”而明细没交代时，该层会被判“说明未覆盖结论”，要补写。

### 稿件核对

`giftbox/copy.py` 把中文稿、英文稿按短说明/明细拆句，标出对象（整盒、某配法、
某配件）与说法，再逐句对照：

* `CONTRADICTS_EVIDENCE`：稿件说法与证据相反；
* `SCOPE_OVERREACH`：把某配件、某型号的排除扩大到整盒；
* `SHORT_DETAIL_CONTRADICTION`：短说明写“不含”，同页明细写含有或可能接触；
* `TRANSLATION_CONTACT_AS_CONTAINS`（退回）：中文“可能接触”译成 contains；
* `TRANSLATION_SCOPE_OVERREACH`（退回）：中文只排除某配件，英文写成整盒排除；
* `STALE_AFTER_CORRECTION`：更正生效后仍按旧供货说法表述；
* `UNRESOLVED_DISPUTE`：拿未决异议去支撑绝对声明。

严重度 `退回` 与 `须修改` 阻断交付，`提示` 提醒补证据。

### 渠道与页面

`giftbox/channel.py` 以回执为准，按“展示面 + 配法 + 语言 + 层”记录实际状态。
稿件的 `status` 不能代替回执：英译可能已上线而中文详情缓存仍是旧版，此时该
语言页面上的矛盾仍算数，不会因为“发稿成功”就消失。

* `pages`：各页面在语言、展示面上的可用性与实际生效层；
* `actions`：每个配法的 `可提交` / `须重发` / `须下架该配法` / `无可用说明`，
  并细分到语言与层；互不依赖的搭配照常保留；
* `stale_readers`：仍生效的旧页面会让哪些顾客读到不同意思。

活动橱窗撤下其中一款后，剩下的配法若继续共用同一条短说明，仍按该短说明的
对象核对；回执里“卡片独立”的配法不并入共用范围。

### 作为库使用

```python
from giftbox import load

editing = load("materials/desk.jsonl")
editing.status("X01").status("杏仁")        # 明确含有
editing.actions[0].status                   # 须下架该配法
editing.citations("X01")                    # 逐配件引用来源
editing.history_doc("X01")                  # 声明沿革
editing.copy_comparison("迎春商品页", "en")  # 待发 vs 在售
editing.report()                            # 可 JSON 化总报告
```

演练场景见 `examples/sample_desk.py`（同名产品、只换一份文书的更正、表注型
号、共用橱窗短说明）。
