#!/usr/bin/env python3
"""从 data/<name>/manifest.csv 生成：
  agent_inputs.jsonl   每行一个 Agent 输入 JSON（对齐《电商图搜Agent执行Prompt》输入格式）
  gold_template.csv    人工标注模板（label / rationale / conflict_attributes 留空）
用法：python3 scripts/build_testset.py eval_v0
"""
import csv, json, os, sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(SCRIPTS, "..", "data")


def main():
    sub = sys.argv[1] if len(sys.argv) > 1 else "eval_v0"
    root = os.path.join(DATA_DIR, sub)
    rows = list(csv.DictReader(open(os.path.join(root, "manifest.csv"), encoding="utf-8")))

    inputs_path = os.path.join(root, "agent_inputs.jsonl")
    with open(inputs_path, "w", encoding="utf-8") as f:
        for r in rows:
            obj = {
                "pair_id": r["pair_id"],
                "search_image": r["search_image"],
                "bbox": None,
                "product": {
                    "title": r["product_title"],
                    "main_image": r["product_main_image"],
                    # 轮播图剔除搜索图本身，避免 Agent 靠图像完全一致作弊
                    "carousel_images": [p for p in r["product_other_images"].split(";")
                                        if p and os.path.basename(p) != os.path.basename(r["search_image"])],
                    "skus": [],  # ABO 无 SKU 图文结构
                },
            }
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    gold_path = os.path.join(root, "gold_template.csv")
    fields = ["pair_id", "relation", "label_hint", "gold_label", "conflict_attributes", "rationale", "annotator"]
    with open(gold_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({
                "pair_id": r["pair_id"], "relation": r["relation"], "label_hint": r["label_hint"],
                "gold_label": "", "conflict_attributes": "", "rationale": "", "annotator": "",
            })

    print(f"Agent 输入：{inputs_path}（{len(rows)} 条）")
    print(f"标注模板：{gold_path}")
    print("提示：same_listing 可预填 2、cross_type 可预填 0 后抽检；same_type 必须人工判 0 或 1。")


if __name__ == "__main__":
    main()
