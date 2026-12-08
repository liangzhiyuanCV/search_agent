#!/usr/bin/env python3
"""统计现有 655 组配对的分层结构，为 SFT 切分方案提供依据。

用法：python3.13 scripts/split_stats.py
输出：直接打印报告。只读，不改数据。
"""
import collections, csv, gzip, json, os, sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PAIRS = os.path.join(ROOT, "data", "samples", "abo_pairs.csv")
LISTINGS_DIR = os.path.join(ROOT, "data", "raw", "abo", "listings", "metadata")


def load_pairs():
    return list(csv.DictReader(open(PAIRS, encoding="utf-8")))


def _first(rec, key):
    v = rec.get(key)
    if isinstance(v, list) and v:
        return str(v[0].get("value", "")).strip()
    return ""


def load_listings():
    """ABO listings 是 jsonl.gz，每行一个 listing 对象。"""
    out = []
    files = sorted(f for f in os.listdir(LISTINGS_DIR) if f.endswith(".json.gz"))
    for fn in files:
        with gzip.open(os.path.join(LISTINGS_DIR, fn), "rt", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict):
                    continue
                out.append({"product_type": _first(rec, "product_type"),
                            "brand": _first(rec, "brand"),
                            "item_id": rec.get("item_id", ""),
                            "main_image_id": rec.get("main_image_id", "")})
    return out


def hist(counter, top=12):
    items = counter.most_common()
    total = sum(counter.values())
    lines = [f"  {'项':<28}{'组数':>7}{'占比':>8}"]
    for k, v in items[:top]:
        lines.append(f"  {str(k)[:28]:<28}{v:>7}{v / total * 100:>7.1f}%")
    if len(items) > top:
        rest = sum(v for _, v in items[top:])
        lines.append(f"  {'（其余 ' + str(len(items) - top) + ' 项）':<28}{rest:>7}{rest / total * 100:>7.1f}%")
    return "\n".join(lines)


def main():
    pairs = load_pairs()
    n = len(pairs)
    print(f"=== 一、现有配对集（{n} 组）===\n")

    print("关系分布：")
    print(hist(collections.Counter(p["relation"] for p in pairs)))

    empties = sum(1 for p in pairs if not p["product_brand"].strip())
    brands = collections.Counter(p["product_brand"] for p in pairs if p["product_brand"].strip())
    cats = collections.Counter(p["product_type"] for p in pairs)
    print(f"\n品牌：{len(brands)} 个，空值 {empties} 组（{empties / n * 100:.1f}%）")
    print(f"类目：{len(cats)} 个")

    # 每个类目几个组
    per = collections.Counter(cats.values())
    print("\n每个类目下的组数分布：")
    for k in sorted(per):
        print(f"  {k} 组/类目：{per[k]} 个类目")

    # 品牌级切分可行性
    print("\n品牌样本量分布（品牌级切分依据）：")
    bper = collections.Counter(brands.values())
    for k in sorted(bper):
        if k <= 5 or bper[k] <= 3:
            print(f"  {k} 组/品牌：{bper[k]} 个品牌")
    print(f"  品牌最多组数：{max(brands.values())}（{brands.most_common(1)[0][0]}）")

    # listing 重叠
    listings_used = set()
    for p in pairs:
        listings_used.add(p["product_main_image"])
        listings_used.add(p["search_image"])
    print(f"\n涉及图片 {len(listings_used)} 张")

    # 关系 × 类目集中度
    print("\n各关系的类目集中度：")
    for rel in ("same_listing", "same_type", "cross_type"):
        c = collections.Counter(p["product_type"] for p in pairs if p["relation"] == rel)
        print(f"  {rel:<14}{len(c):>4} 个类目，平均每类 {sum(c.values()) / len(c):.1f} 组")

    # 三档标签的类目是否重叠
    print("\n=== 二、全量 ABO 的可切分性 ===\n")
    print("读取 listings 元数据…")
    listings = load_listings()
    print(f"listing 总数：{len(listings):,}")

    cat_count = collections.Counter(l["product_type"] for l in listings if l["product_type"].strip())
    print(f"product_type 总数：{len(cat_count)}")
    print("\n头部类目：")
    print(hist(cat_count, top=8))

    # 去掉超大类目后的可配对数估算
    for cap in (0.10, 0.05):
        keep = {c: v for c, v in cat_count.items() if v / len(listings) <= cap}
        print(f"\n剔除占比 >{cap:.0%} 的类目后：{len(keep)} 个类目，"
              f"{sum(keep.values()):,} 条 listing")

    # 每个类目的品牌数（能否配同类目不同品牌）
    cat_brands = collections.defaultdict(set)
    cat_items = collections.Counter()
    for l in listings:
        c = l["product_type"]
        if c.strip() and l["brand"].strip():
            cat_brands[c].add(l["brand"])
            cat_items[c] += 1
    multi = {c: len(b) for c, b in cat_brands.items() if len(b) >= 5 and cat_items[c] >= 50}
    print(f"\n同时满足「≥5 个品牌」且「≥50 条 listing」的类目：{len(multi)} 个")
    print(f"这些类目合计 listing：{sum(cat_items[c] for c in multi):,}")
    print("  示例：" + "、".join(list(multi)[:8]))

    # 三档配比能备多少
    print("\n=== 三、结论用的数字 ===\n")
    print(f"  · 现有 {n} 组覆盖 {len(cats)} 个类目 → 平均每类 {n / len(cats):.1f} 组")
    print(f"  · 类目级 4 折切分：每折测试集约 {n / 4:.0f} 组，覆盖 {len(cats) / 4:.0f} 个类目，"
          f"每类不足 1 组")
    print(f"  · 品牌级 5 折切分：每折测试集约 {n / 5:.0f} 组")


if __name__ == "__main__":
    main()