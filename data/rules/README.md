# 类目规则库

机器可读的类目规则，供 `scripts/category_rules.py`（工具 2：`lookup_category_rule`）查询。
纯标准库实现，不依赖 API、不依赖第三方包。

## 文件

- `category_rules.json`：规则本体，18 个类目 / 83 条属性
- 校验：`python3 scripts/category_rules.py --validate`
- 自测：`python3 scripts/category_rules.py --selftest`
- 查询：`python3 scripts/category_rules.py "运动鞋" --text`

## 数据结构

```
{
  "schema_version": "0.1",
  "defaults": { rule_id, attributes, ignorable, confusable },   # 未命中时的 G4 通用兜底
  "categories": [
    { id, rule_id, name, aliases, parent?, attributes[], ignorable[], confusable[], cases? }
  ]
}
```

每条属性：

| 字段 | 取值 | 说明 |
|---|---|---|
| `name` | 文字 | 属性名，子类目同名属性会覆盖父类目 |
| `level` | `decisive` / `general` / `ignorable` | 决定性 / 一般 / 可忽略，含义见下 |
| `evidence` | `image` / `text` / `both` | 该属性主要靠图像还是文本核验 |
| `check` | 疑问句 | **必须是一个可执行、可回答的观察动作** |

属性分级：

- `decisive`：此处不同 → 一定不是同一商品（判 1 或 0）
- `general`：此处不同 → 降为 1；此处相同 → 不能单独支撑判 2
- `ignorable`：不同也不算差异（角度、背景、光照、遮挡、尺码等）

## 写作规范（`--validate` 会检查）

1. `check` 必须是疑问句，且写到"看哪儿、看什么"的粒度（如"大底花纹的沟槽数量与分布是否逐段一致？"），不能写"设计是否一致"这类无法执行的空话。
2. `check` 里**不得出现标签结论**（不允许"判1""标签为2"之类）。规则只定义看什么，判定权留在模型与规范。
3. 每个类目必须有 `aliases`，否则无法被检索命中。
4. 泛类目的别名不要包含子类目专属词（会造成别名冲突，校验会报错）。

## 与规范的关系

`docs/电商图搜Agent判定规范.md` 第 3 节保留原则性条目与典型案例，**具体属性清单以本文件为准**。两者用 `rule_version` 对齐；改规则库时同步更新第 3 节的版本号，避免出现两套口径。

## 当前覆盖

ABO `product_type` 17/17 全覆盖（这是为了让 eval_v0 上"类目命中率"这个指标有意义）。
未命中的查询返回 `hit=false` + `DEFAULT-G4` 兜底，调用方应据此记 `category_rule_hit=false`，用于离线归集待补类目——这一步是批处理脚本，不做成工具。
