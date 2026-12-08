# 电商图搜 Agent

判定「用户搜索图 vs 候选商品」的关系：0 不同商品 / 1 同主体但属性不同 / 2 同主体且属性全同 / -1 无法决策，并给出属性级判断依据。

## 目录结构

```
电商图搜Agent/
├── README.md                 本文件
├── docs/                     文档
│   ├── 电商图搜Agent判定规范.md      判定规则 v1.0（G0–G9 通用规则 + 类目规则 + 案例库）
│   ├── 电商图搜Agent执行Prompt.md    Agent 运行指令 + 输入/输出 Schema
│   ├── 电商图搜Agent数据集调研报告.md 开源数据集调研
├── examples/                 示例输出（各 1 条）
│   ├── sft_sample.jsonl      反推生成的 SFT 训练样本（含 messages / loss_mask / image_map）
│   └── trace_sample.jsonl    带工具的推理轨迹（含每轮工具调用与 token）
├── data/                     数据
│   ├── README.md             数据说明（来源、许可、阻塞项）
│   ├── raw/                  原始数据：ABO 元数据与图片（3.5 GB）、MEP-3M 标注样本
│   ├── samples/              655 组候选配对清单 + 可勾选的预览页
│   └── eval_v0/              最小测试集（20 组）：manifest / images / agent_inputs / gold_template / 模型输出
└── scripts/                  代码
    ├── build_pairs.py        从 ABO 构造配对清单
    ├── make_preview.py       生成可勾选的 HTML 预览页
    ├── materialize_subset.py 把勾选导出的 CSV 物化成独立数据集
    ├── build_testset.py      生成 Agent 输入（jsonl）与人工标注模板
    ├── run_eval.py           单次多模态调用批量评测（无工具循环）
    ├── agent_loop.py         最小 agent loop：可插拔工具（默认只装 crop_zoom）+ 最多 3 轮工具调用 + trace 落盘（需 python3.13）
    ├── sft_translate.py      三步翻译：强模型 + 金标 → 校验过的工具轨迹 → SFT 样本（需 python3.13）
    ├── split_stats.py        配对集与 ABO 的分层统计，为训练/测试切分提供依据
    └── category_rules.py     类目规则查询工具（纯标准库）
```

## 快速开始

```bash
cd ~/Documents/电商图搜Agent

# 1) 浏览数据并勾选子集（本地打开）
open data/samples/样本预览.html            # 勾选后导出 subset_xxx.csv 到下载目录

# 2) 物化为独立数据集
python3 scripts/materialize_subset.py ~/Downloads/subset_xxx.csv
python3 scripts/build_testset.py xxx        # 生成 data/xxx/agent_inputs.jsonl + gold_template.csv

# 3) 标注金标后跑评测
export DASHSCOPE_API_KEY=sk-xxx             # 百炼 API Key，不要写进代码
python3 scripts/run_eval.py xxx                                 # 单次调用（学生默认 qwen3.5-35b-a3b）
python3.13 scripts/agent_loop.py xxx --limit 3                    # 带工具的 loop：默认只装 crop_zoom，最多 3 轮
python3.13 scripts/agent_loop.py xxx --tools crop_zoom,lookup_category_rules --max-tool-rounds 5
python3.13 scripts/agent_loop.py xxx --no-tools                   # 消融基线
python3.13 scripts/sft_translate.py xxx                         # 用金标反推 SFT 轨迹（teacher 默认 qwen3.8-27b；--tools / --max-tool-rounds 与 loop 对齐）
```

## 当前状态（2026-12-09）

- 判定规范 v1.0 已确认生效；执行 Prompt 已对齐规范。
- 最小 agent loop 已打通：默认只装 `crop_zoom`、最多 3 轮工具调用；`qwen3.8-27b`（teacher）与 `qwen3.5-35b-a3b`（学生）均已真实跑通。
- eval_v0（20 组）金标已确认；全量 20 组评测与消融尚未跑。
- 待办：跑完 eval_v0 并统计弃权率与 1↔2 混淆；SFT 轨迹批量生成；训练/测试集按类目隔离构造。

## 数据来源与许可

- `data/eval_v0/images_original/` 中的商品图来自 **Amazon Berkeley Objects (ABO)** 数据集，遵循 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 许可。原始数据版权归 Amazon 所有，使用或再分发时请保留此署名。
- `data/rules/category_rules.json` 为本项目自编写的类目属性规则，可自由修改。
- 其余数据（`data/raw/`，3.6 GB）不随仓库分发，按 `data/README.md` 自行下载。

## 约定

- 路径：清单中的图片路径相对 `data/`；测试集内路径相对该测试集目录。
- 规范只读：Agent 运行时只查询 `docs/电商图搜Agent判定规范.md`，修改须人工评审并升版。
- 密钥：API Key 只通过环境变量 `DASHSCOPE_API_KEY` 传入，不写入任何文件。
