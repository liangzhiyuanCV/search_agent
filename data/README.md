# 数据说明

更新日期：2026-12-03
本目录是项目数据根目录；清单中的图片路径均相对本目录。

## 目录

| 路径 | 内容 | 体积 | 来源 / 许可 |
|---|---|---|---|
| `raw/abo/listings/metadata/` | ABO 商品元数据，147,127 条 listing（多语言标题、品牌、颜色、材质、型号、product_type），16 个 json.gz 分片 | 83 MB | Amazon Berkeley Objects，CC BY 4.0（可商用） |
| `raw/abo-images/images/small/` | ABO 商品小图 398,212 张（最长边 256px），`metadata/images.csv.gz` 为 image_id → 路径映射 | 3.5 GB | 同上 |
| `raw/mep-3m/` | MEP-3M 中文标注样本 1,000 条（三级类目、标题、OCR）+ 599 类目层级表 | <1 MB | MEP-3M，非商用 |
| `samples/abo_pairs.csv` | 从 ABO 构造的 655 组候选配对（same_listing 300 / same_type 275 / cross_type 80） | 252 KB | 由 `scripts/build_pairs.py` 生成 |
| `samples/样本预览.html` | 可勾选的预览页，勾选后导出子集 CSV | 420 KB | 由 `scripts/make_preview.py` 生成 |
| `samples/subset_eval_v0.csv` | 首次勾选导出的原始 CSV（路径为整理前的旧格式，仅留档） | — | — |
| `eval_v0/` | 最小测试集 20 组，详见其 README | 1 MB | — |

## 重新生成

```bash
cd data
python3 ../scripts/build_pairs.py --metadata-dir raw/abo/listings/metadata --image-root raw/abo-images \
    --out samples/abo_pairs.csv --num-same-listing 300 --num-same-type 300 --num-cross-type 100
cd .. && python3 scripts/make_preview.py
```

## 未能下载的数据

| 数据 | 阻塞原因 | 解决方式 |
|---|---|---|
| Shopee Product Matching（同款分组，最贴合任务） | Kaggle 需登录并接受竞赛规则 | 提供 Kaggle API Token 或浏览器登录后下载 |
| Products-10K（京东 SKU 级，含商家图 + 用户实拍图） | OneDrive 不可达；Kaggle 需登录 | 手动下载后放入 `raw/` |
| MEP-3M 全量图片（67 GB） | 百度网盘 + 提取码；体积超本机空间 | 外接硬盘或云主机 |
| Retail-786k / DeepFashion2 / Street2Shop | Zenodo / Google Drive 不可达 | 换网络环境 |

本机磁盘可用约 9 GB，全量数据集无法存放。

## 注意

- ABO 为英文商品、白底棚拍图，只能验证流程与属性比对逻辑，不代表线上「用户实拍 vs 商品主图」分布。
- 无 SKU 图文结构，规范 G3 无法在现有数据上验证，需业务方取数。
