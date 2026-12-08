#!/usr/bin/env python3
"""把浏览器导出的子集 CSV 物化成独立数据集目录：
    python3 scripts/materialize_subset.py ~/Downloads/subset_eval_v0.csv
会创建 data/<名称>/，其中：
    manifest.csv   子集清单（图片路径已改写为子集内相对路径）
    images/        复制过来的图片（文件名 = 图片 id 哈希，避免重名）
"""
import csv, os, shutil, sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.normpath(os.path.join(SCRIPTS, "..", "data"))


def main():
    if len(sys.argv) < 2:
        sys.exit("用法：python3 scripts/materialize_subset.py <subset_xxx.csv>")
    src = sys.argv[1]
    name = os.path.splitext(os.path.basename(src))[0].replace("subset_", "")
    out_dir = os.path.join(DATA_DIR, name)
    img_dir = os.path.join(out_dir, "images")
    os.makedirs(img_dir, exist_ok=True)

    rows = list(csv.DictReader(open(src, encoding="utf-8-sig")))
    copied, missing = {}, []

    def copy(rel):
        if not rel:
            return ""
        src_path = os.path.normpath(os.path.join(DATA_DIR, rel))
        if not os.path.exists(src_path):
            missing.append(rel)
            return ""
        dst = os.path.join(img_dir, os.path.basename(rel))
        if not os.path.exists(dst):
            shutil.copy2(src_path, dst)
        return os.path.join("images", os.path.basename(rel))

    for r in rows:
        r["search_image"] = copy(r["search_image"])
        r["product_main_image"] = copy(r["product_main_image"])
        r["product_other_images"] = ";".join(filter(None, (copy(p) for p in r["product_other_images"].split(";"))))

    out_csv = os.path.join(out_dir, "manifest.csv")
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    n_img = len(os.listdir(img_dir))
    print(f"子集：{out_dir}")
    print(f"样本：{len(rows)} 组，图片：{n_img} 张，缺失：{len(missing)}")
    if missing:
        print("缺失路径（前 5 条）：", *missing[:5], sep="\n  ")


if __name__ == "__main__":
    main()
