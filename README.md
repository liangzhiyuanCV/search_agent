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
│   ├── sft_sample.json        反推生成的 SFT 训练样本（含 messages / loss_mask / image_map）
│   └── trace_sample.json      带工具的推理轨迹（含每轮工具调用与 token）
├── data/                     数据
│   ├── eval_demo/            最小可运行验证集：1 组配对、5 张 ABO 原图、金标
│   └── rules/                类目属性规则库（18 类目 / 83 属性）+ 说明
└── scripts/                  代码
    ├── agent_loop.py         最小 agent loop：可插拔工具（默认只装 crop_zoom）+ 最多 3 轮工具调用 + 流式收包 + trace 落盘（需 python3.13 + Pillow）
    ├── agent_loop_sdk.py     同上，改用 openai 官方 SDK 发请求，多一个 --workers 并发（需 python3.13 + Pillow + openai）
    ├── sft_translate.py      三步翻译：强模型 + 金标 → 校验过的工具轨迹 → SFT 样本（需 python3.13）
    ├── run_eval.py           单次多模态调用批量评测（无工具循环）
    ├── category_rules.py     类目规则查询工具（纯标准库）
    ├── build_pairs.py        从 ABO 元数据构造配对清单
    ├── build_testset.py      由配对清单生成 Agent 输入（jsonl）与金标模板
    └── split_stats.py        配对集与 ABO 的分层统计，为训练/测试切分提供依据
```

完整数据（ABO 原始数据 3.6 GB、655 组候选配对、20 组测试集 eval_v0）以及数据下载 / 预览勾选脚本不随仓库分发，见 `data/README.md`。

## 快速开始

依赖：Python 3.12+ 与 Pillow（`agent_loop_sdk.py` 另需 `pip install openai`）；任意 OpenAI 兼容的模型接口（默认百炼）。

```bash
git clone git@github.com:liangzhiyuanCV/search_agent.git
cd search_agent
export LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1   # 换成任意 OpenAI 兼容端点
export LLM_API_KEY=sk-xxx                       # 只走环境变量，不要写进代码

python3.13 scripts/agent_loop.py eval_demo      # 带工具的 loop：默认只装 crop_zoom，最多 3 轮
python3.13 scripts/agent_loop.py eval_demo --tools crop_zoom,lookup_category_rules --max-tool-rounds 5
python3.13 scripts/agent_loop.py eval_demo --no-tools                       # 消融基线
python3.13 scripts/agent_loop_sdk.py eval_demo --workers 4                  # 同一套流程走 openai SDK，4 条并发
python3.13 scripts/sft_translate.py eval_demo    # 用金标反推 SFT 轨迹（teacher 默认 qwen3.8-27b；--tools / --max-tool-rounds 与 loop 对齐）
python3 scripts/run_eval.py eval_demo            # 单次调用（学生默认 qwen3.5-35b-a3b）

# 便于阅读：给 agent_loop.py 或 sft_translate.py 加 --pretty，会在 .jsonl 旁边另写一份同名 .json
python3.13 scripts/agent_loop.py eval_demo --pretty
python3.13 scripts/agent_loop.py eval_demo --show-stream   # 看流式增量；--no-stream 可退回一次性 JSON
```

`agent_loop.py` 和 `sft_translate.py` 的结果默认写成 `.jsonl`（每行一条记录，供训练、评测和断点续跑使用）。加 `--pretty` 后额外输出一份带缩进的 `.json`，其中模型输出里内嵌的 JSON 字符串已展开，只供阅读，不用于训练。

`agent_loop_sdk.py` 与 `agent_loop.py` 是同一套流程的两版实现：工具、提示词、消息排列全部复用，轨迹字段逐字一致，只是前者走 `openai` SDK（自带超时与重试）、支持 `--workers` 并发。它的输出文件名额外带 `-sdk` 后缀，不会覆盖 urllib 版的结果，两者可直接对跑比较。

两版都默认走 `stream=True`（SSE）：文本增量边到边收，`tool_calls` 的 `arguments` 分片按 `index` 累积拼好，收完仍还原成普通 response 的 dict，下游逻辑不变。加 `--show-stream` 可以把增量实时打到 stderr；服务端 SSE 兼容有问题时用 `--no-stream` 退回一次性 JSON。

`agent_inputs.jsonl` 的每一行是一组输入：搜索图、商品主图、最多 4 张轮播图、标题、可选 SKU；图片路径相对测试集目录。换成你自己的数据只需按同样格式准备该文件。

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
- 接口：`LLM_BASE_URL`（OpenAI 兼容 base url，可写 `.../v1` 或完整的 `.../chat/completions`，默认百炼）与 `LLM_API_KEY` 两个环境变量；`enable_thinking`、`response_format` 只在百炼端点下发，其它端点自动跳过。
- 密钥：API Key 只通过环境变量 `LLM_API_KEY`（兼容旧名 `DASHSCOPE_API_KEY`）传入，不写入任何文件。
