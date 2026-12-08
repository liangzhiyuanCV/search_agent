#!/usr/bin/env python3
"""从 ABO 数据集构造电商图搜判定用的样本对清单。

输入的三种候选关系：
  - same_listing_pair: 同一商品的不同目录图（主图 vs 其他图）→ 标签 2 的强候选
  - same_type_pair:    同 product_type、不同 brand 或 model → 标签 0/1 的候选（需人工确认）
  - cross_type_pair:   不同 product_type → 标签 0 的候选

输出 manifest.csv，字段对齐《电商图搜Agent判定规范》v1.0 的输入结构：
  pair_id, relation, label_hint, search_image, product_main_image,
  product_other_images, product_title, product_brand, product_color,
  product_model, product_type, product_material
"""

import argparse
import csv
import glob
import gzip
import json
import os
import random
from collections import defaultdict


def load_image_map(image_root):
    """读取 image_id → 相对路径 的映射。"""
    mapping = {}
    path = os.path.join(image_root, "images", "metadata", "images.csv.gz")
    with gzip.open(path, "rt") as f:
        next(f)
        for line in f:
            parts = line.rstrip("\n").split(",")
            if len(parts) >= 4:
                mapping[parts[0]] = parts[3]
    return mapping


def load_listings(metadata_dir):
    """读取 ABO 元数据，返回精简后的 listing 列表。"""
    items = []
    for path in sorted(glob.glob(os.path.join(metadata_dir, "listings_*.json.gz"))):
        with gzip.open(path, "rt") as f:
            for line in f:
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    continue
                items.append(normalize(raw))
    return items


def pick(values, lang="en_US"):
    """从 ABO 的多语言字段中取一个值。"""
    if not values:
        return ""
    for v in values:
        if v.get("language_tag") == lang and v.get("value"):
            return v["value"]
    for v in values:
        if v.get("value"):
            return str(v["value"])
    return ""


def normalize(raw):
    item_id = raw.get("item_id", "")
    main_id = raw.get("main_image_id", "")
    other_ids = raw.get("other_image_id", []) or []
    return {
        "item_id": item_id,
        "product_type": pick(raw.get("product_type")),
        "brand": pick(raw.get("brand")),
        "model": pick(raw.get("model_number")) or pick(raw.get("model_name")),
        "color": pick(raw.get("color")),
        "material": pick(raw.get("material")),
        "style": pick(raw.get("style")),
        "title": pick(raw.get("item_name")),
        "main_image_id": main_id,
        "other_image_ids": [i for i in other_ids if i],
    }


def image_path(root, image_id):
    """通过 images.csv.gz 的映射取小图路径。"""
    rel = IMAGE_MAP.get(image_id)
    return os.path.join(root, "images", "small", rel) if rel else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--metadata-dir", required=True, help="ABO listings/metadata 目录")
    ap.add_argument("--image-root", required=True, help="解压后的 abo-images-small 根目录")
    ap.add_argument("--out", default="manifest.csv")
    ap.add_argument("--num-same-listing", type=int, default=200)
    ap.add_argument("--num-same-type", type=int, default=200)
    ap.add_argument("--num-cross-type", type=int, default=100)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    random.seed(args.seed)
    global IMAGE_MAP
    IMAGE_MAP = load_image_map(args.image_root)
    print(f"图片映射：{len(IMAGE_MAP)}")
    items = load_listings(args.metadata_dir)
    items = [i for i in items if i["main_image_id"] and i["product_type"]]
    print(f"可用 listing：{len(items)}")

    # 只有元数据里出现的图片才存在于小图包中
    def has(path):
        return os.path.exists(path)

    rows = []

    # 1) 同一 listing 的多图对：标签 2 候选
    multi = [i for i in items if i["other_image_ids"]]
    print(f"含多图的 listing：{len(multi)}")
    for it in random.sample(multi, min(args.num_same_listing, len(multi))):
        other = next((o for o in it["other_image_ids"] if has(image_path(args.image_root, o))), None)
        if not other:
            continue
        rows.append({
            "relation": "same_listing",
            "label_hint": 2,
            "search_image": image_path(args.image_root, other),
            "product_main_image": image_path(args.image_root, it["main_image_id"]),
            "product_other_images": ";".join(
                image_path(args.image_root, o) for o in it["other_image_ids"] if has(image_path(args.image_root, o))
            ),
            "product_title": it["title"],
            "product_brand": it["brand"],
            "product_color": it["color"],
            "product_model": it["model"],
            "product_type": it["product_type"],
            "product_material": it["material"],
        })

    # 2) 同 product_type、不同 brand/model：标签 0/1 候选
    by_type = defaultdict(list)
    for it in items:
        by_type[it["product_type"]].append(it)
    typed = [t for t, v in by_type.items() if len(v) >= 10]
    print(f"可选 product_type：{len(typed)}")
    for _ in range(args.num_same_type):
        t = random.choice(typed)
        a, b = random.sample(by_type[t], 2)
        if a["item_id"] == b["item_id"]:
            continue
        if a["brand"] and b["brand"] and a["brand"].lower() == b["brand"].lower() and a["model"] == b["model"]:
            continue  # 同品牌同型号，更像同款，留给 2 的候选
        rows.append({
            "relation": "same_type",
            "label_hint": "0/1",
            "search_image": image_path(args.image_root, b["main_image_id"]),
            "product_main_image": image_path(args.image_root, a["main_image_id"]),
            "product_other_images": ";".join(
                image_path(args.image_root, o) for o in a["other_image_ids"] if has(image_path(args.image_root, o))
            ),
            "product_title": a["title"],
            "product_brand": a["brand"],
            "product_color": a["color"],
            "product_model": a["model"],
            "product_type": a["product_type"],
            "product_material": a["material"],
        })

    # 3) 跨 product_type：标签 0
    for _ in range(args.num_cross_type):
        a, b = random.sample(items, 2)
        if a["product_type"] == b["product_type"]:
            continue
        rows.append({
            "relation": "cross_type",
            "label_hint": 0,
            "search_image": image_path(args.image_root, b["main_image_id"]),
            "product_main_image": image_path(args.image_root, a["main_image_id"]),
            "product_other_images": "",
            "product_title": a["title"],
            "product_brand": a["brand"],
            "product_color": a["color"],
            "product_model": a["model"],
            "product_type": a["product_type"],
            "product_material": a["material"],
        })

    for idx, r in enumerate(rows, 1):
        r["pair_id"] = f"abo_{idx:05d}"

    fields = ["pair_id", "relation", "label_hint", "search_image", "product_main_image",
              "product_other_images", "product_title", "product_brand", "product_color",
              "product_model", "product_type", "product_material"]
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    print(f"已写出 {len(rows)} 对 → {args.out}")
    # 校验图片是否真实存在
    missing = sum(1 for r in rows if not os.path.exists(r["search_image"]))
    print(f"搜索图缺失：{missing}")


if __name__ == "__main__":
    main()
