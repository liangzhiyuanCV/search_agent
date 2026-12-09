# eval_demo：最小可运行验证集

1 组配对（`abo_00002`），5 张图片，用于确认整条链路能跑通。完整 20 组测试集 `eval_v0` 未随仓库分发。

| 文件 | 说明 |
|---|---|
| `agent_inputs.jsonl` | Agent 输入：搜索图 + 商品主图 + 3 张轮播图 + 标题 |
| `gold_template.csv` | 金标（`gold_label = 2`，同主体且属性完全相同） |
| `manifest.csv` | 配对来源（ABO listing / 图片 id） |
| `images_original/` | 5 张 ABO 原图，CC BY 4.0，版权归 Amazon |

运行：

```bash
export LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
export LLM_API_KEY=sk-xxx
python3.13 scripts/agent_loop.py eval_demo            # 带工具，输出 traces_*.jsonl
python3.13 scripts/sft_translate.py eval_demo        # 反推 SFT 轨迹，输出 sft_*.jsonl
```

生成结果会落在本目录，已被 `.gitignore` 排除。
