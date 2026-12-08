# 数据说明

## 仓库内包含

| 路径 | 内容 | 来源 / 许可 |
|---|---|---|
| `eval_demo/` | 最小可运行验证集：1 组配对（搜索图 + 商品主图 + 3 张轮播图）、金标、清单，见其 README | 图片来自 Amazon Berkeley Objects，CC BY 4.0 |
| `rules/category_rules.json` | 类目属性规则库：18 个类目 / 83 条属性，由 `scripts/category_rules.py` 读取 | 本项目编写，可自由修改 |
| `rules/README.md` | 规则库结构、写作规范、与判定规范的关系 | 本项目 |

## 不随仓库分发

完整数据体量大，按需自行下载：

| 数据 | 体积 | 获取方式 |
|---|---|---|
| ABO 商品元数据（147,702 条 listing） | 83 MB | `https://amazon-berkeley-objects.s3.amazonaws.com/archives/amazon_berkeley_objects.tar.gz` |
| ABO 商品小图（398,212 张，最长边 256px） | 3.3 GB | `https://amazon-berkeley-objects.s3.amazonaws.com/archives/amazon_berkeley_objects_images_small.tar.gz` |
| ABO 原图（按需单张拉取） | 单张 0.1–1 MB | `https://amazon-berkeley-objects.s3.amazonaws.com/images/original/<hash 前两位>/<3dhash>.jpg` |

ABO 遵循 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，版权归 Amazon，再分发须保留署名。

## 用自己的数据

任何测试集目录只要包含以下文件即可被脚本直接使用：

```
<name>/
├── agent_inputs.jsonl     每行一组输入，图片路径相对本目录
└── gold_template.csv      pair_id, relation, gold_label, conflict_attributes, ...
```

`agent_inputs.jsonl` 单行格式：

```json
{"pair_id": "demo_00001", "search_image": "images/a.jpg", "bbox": null,
 "product": {"title": "商品标题", "main_image": "images/b.jpg",
             "carousel_images": ["images/c.jpg"], "skus": []}}
```

## 数据集局限

ABO 为英文商品、白底棚拍图，只能验证流程与属性比对逻辑，不代表线上「用户实拍 vs 商品主图」的分布。
