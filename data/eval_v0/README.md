# eval_v0 · 最小规模测试集

版本：v0（2026-12-03）
来源：ABO（Amazon Berkeley Objects，CC BY 4.0）经 `data/samples/样本预览.html` 人工勾选导出
规模：20 组，111 张图

## 构成

| relation | 组数 | 金标 | 状态 |
|---|---|---|---|
| same_listing（同商品多图） | 6 | 2 | 预填，待抽检 |
| same_type（同品类不同品牌） | 10 | 1 | 用户已确认 |
| cross_type（跨品类） | 4 | 0 | 预填，待抽检 |

覆盖 17 个 product_type（鞋、枕头、灯泡、白板、食品切片器等）。

## 文件

- `manifest.csv`：20 组清单，图片路径为本目录内相对路径
- `images/`：111 张 256px 小图（ABO `images/small`），文件名 = 图片哈希
- `images_original/`：同 111 张的 ABO 原图（`images/original`，长边最高 2560px），33.1 MB，供裁剪放大使用；由 `scripts/download_originals.py eval_v0` 按需下载
- `resized_1024/`：送模型前的 1024px 缩放缓存，由 `run_eval.py` 用 sips 自动生成，可随时删除
- `agent_inputs.jsonl`：每行一条 Agent 输入，字段对齐 `docs/电商图搜Agent执行Prompt.md`；`bbox` 为 null，`skus` 为空（ABO 无 SKU 结构）；搜索图已从轮播图中剔除以防泄漏
- `gold_template.csv`：金标表，已填 `gold_label` / `rationale` / `annotator`，`conflict_attributes` 待补
- `outputs_qwen3.8-27b.jsonl`：模型输出，每行 = pair_id + usage + 原始回复 + 解析后的 JSON

## 使用方式

```bash
cd ~/Documents/电商图搜Agent
export DASHSCOPE_API_KEY=sk-xxx
python3 scripts/run_eval.py eval_v0 --model qwen3.8-27b      # 自动跳过已跑样本
# 指定原图 / 缩放尺寸 / 输出后缀
python3 scripts/run_eval.py eval_v0 --src original --max-side 1024 --out-tag orig1024
```

评测指标：整体准确率、弃权率（目标 ≤ 1–2%）、1→2 与 2→1 两类错误分别计数、JSON 合法率。

## 已知局限

- 全部为白色背景棚拍图；`images/` 是 256px 小图，裁剪放大无意义，需改用 `images_original/`
- 无 SKU 图文结构，G3 无法在此集合上验证
- 原图仍为棚拍白底图，没有用户实拍图；只验证流程与属性比对逻辑
- 20 组只够冒烟测试，指标波动大，不据此下结论

## 重新生成

```bash
python3 scripts/materialize_subset.py <导出的 subset_xxx.csv>
python3 scripts/build_testset.py eval_v0
```
