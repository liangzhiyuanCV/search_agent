#!/usr/bin/env python3
"""把某个测试集用到的图，从 ABO 的 images/original（高分辨率原图）按需下载到本地。

用法：
    python3 scripts/download_originals.py eval_v0

输入：data/<subset>/manifest.csv（小图文件名 = 8 位哈希）
输出：data/<subset>/images_original/<哈希>.jpg
说明：images.csv.gz 里 height/width 是原图尺寸，path 形如 a1/a143888e.jpg，
      原图 URL = https://amazon-berkeley-objects.s3.amazonaws.com/images/original/<path>
"""
import csv, gzip, os, sys, time, urllib.request, urllib.error

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DATA = os.path.join(ROOT, "data")
IMAGES_CSV = os.path.join(DATA, "raw", "abo-images", "images", "metadata", "images.csv.gz")
BASE = "https://amazon-berkeley-objects.s3.amazonaws.com/images/original/"


def build_map():
    """basename(哈希.jpg) -> 相对路径(a1/a143888e.jpg)"""
    m = {}
    with gzip.open(IMAGES_CSV, "rt") as f:
        for r in csv.DictReader(f):
            m[os.path.basename(r["path"])] = r["path"]
    return m


def hashes_of(subset_dir):
    hs = set()
    with open(os.path.join(subset_dir, "manifest.csv"), encoding="utf-8") as f:
        for r in csv.DictReader(f):
            hs.add(os.path.basename(r["search_image"]))
            hs.add(os.path.basename(r["product_main_image"]))
            for h in r["product_other_images"].split(";"):
                if h.strip():
                    hs.add(os.path.basename(h.strip()))
    return hs


def fetch(rel, out_path, retries=3):
    for i in range(retries):
        try:
            req = urllib.request.Request(BASE + rel)
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            if not data[:2] == b"\xff\xd8":
                raise RuntimeError("不是 JPEG")
            with open(out_path, "wb") as f:
                f.write(data)
            return len(data)
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(2 * (i + 1))


def main():
    subset = sys.argv[1] if len(sys.argv) > 1 else "eval_v0"
    subset_dir = os.path.join(DATA, subset)
    out_dir = os.path.join(subset_dir, "images_original")
    os.makedirs(out_dir, exist_ok=True)

    m = build_map()
    hs = sorted(hashes_of(subset_dir))
    print(f"{subset}: 需要 {len(hs)} 张原图，映射表 {len(m)} 条")

    ok = skip = miss = 0
    total = 0
    for i, h in enumerate(hs, 1):
        out_path = os.path.join(out_dir, h)
        if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            skip += 1
            total += os.path.getsize(out_path)
            continue
        if h not in m:
            miss += 1
            print(f"  [缺映射] {h}")
            continue
        try:
            n = fetch(m[h], out_path)
            ok += 1
            total += n
        except Exception as e:
            miss += 1
            print(f"  [失败] {h} {e}")
        if i % 20 == 0:
            print(f"  {i}/{len(hs)} …")
    print(f"下载 {ok}，已存在跳过 {skip}，失败/缺 {miss}，合计 {total/1e6:.1f} MB → {out_dir}")


if __name__ == "__main__":
    main()
