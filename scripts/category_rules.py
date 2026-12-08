#!/usr/bin/env python3
"""类目规则查询工具（工具 2：lookup_category_rule）

纯标准库实现，不依赖 API、不依赖 Pillow。规则数据在 data/rules/category_rules.json。

用法：
    python3 scripts/category_rules.py "运动鞋"            # 打印完整 JSON
    python3 scripts/category_rules.py "运动鞋" --text     # 打印给模型看的紧凑清单
    python3 scripts/category_rules.py --selftest          # 跑一批查询，含未命中
    python3 scripts/category_rules.py --validate          # 校验规则库结构与写作规范

设计要点：
1. 只返回"看什么、怎么看"，绝不返回标签结论——规则不得替代判定。
2. 未命中不编造：返回 G4 通用兜底 + hit=false，由调用方记 category_rule_hit=false。
3. 子类目覆盖父类目同名属性；其余属性按父类目顺序保留。
4. 返回带 rule_id / rule_version，供输出字段 rule_refs 引用。
"""
import argparse, json, os, re, sys, unicodedata

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RULES_PATH = os.path.join(ROOT, "data", "rules", "category_rules.json")
VALID_LEVELS = {"decisive", "general", "ignorable"}
VALID_EVIDENCE = {"image", "text", "both"}

_CACHE = {}


def load(path=RULES_PATH):
    if path in _CACHE:
        return _CACHE[path]
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    by_id = {c["id"]: c for c in data["categories"]}
    data["_by_id"] = by_id
    data["_alias_index"] = _build_alias_index(data["categories"])
    _CACHE[path] = data
    return data


def normalize(s):
    """归一化：全角转半角、小写、去空格与标点、去复数尾 s。"""
    s = unicodedata.normalize("NFKC", str(s)).lower()
    s = re.sub(r"[\s\-_/·、，,。.（）()\[\]【】]+", "", s)
    return s


def _build_alias_index(categories):
    idx = {}
    for c in categories:
        keys = [c["name"]] + c.get("aliases", [])
        for k in keys:
            idx.setdefault(normalize(k), []).append(c["id"])
    return idx


def _match_norm(n):
    """精确命中优先；其次做包含匹配（要求较短串长度 >= 2）。"""
    data = load()
    idx = data["_alias_index"]
    if n in idx:
        return idx[n]
    cands = []
    for key, ids in idx.items():
        if len(key) < 2:
            continue
        if n in key or key in n:
            # 命中长度更长的别名更可信
            cands.append((len(key), ids))
    if not cands:
        return []
    cands.sort(key=lambda x: -x[0])
    return cands[0][1]


def _chain(cid):
    """返回从根到自身的类目链（本库只有两级）。"""
    data = load()
    c = data["_by_id"][cid]
    chain = [c]
    if c.get("parent"):
        chain.insert(0, data["_by_id"][c["parent"]])
    return chain


def _merge_attributes(chain):
    """父类目属性在前，子类目同名属性覆盖。"""
    merged, order = {}, []
    for c in chain:
        for a in c.get("attributes", []):
            key = a["name"]
            if key not in merged:
                order.append(key)
            merged[key] = {**a, "from": c["rule_id"]}
    return [merged[k] for k in order]


def _merge_list(chain, field):
    out, seen = [], set()
    for c in chain:
        for item in c.get(field, []):
            if item not in seen:
                seen.add(item)
                out.append(item)
    return out


def lookup(query, path=RULES_PATH):
    """查询类目规则。返回 dict，含 hit / rule_ids / attributes / ignorable 等。"""
    data = load(path)
    n = normalize(query)
    ids = _match_norm(n) if n else []
    if not ids:
        d = data["defaults"]
        return {
            "hit": False,
            "query": query,
            "category_id": None,
            "category_name": None,
            "rule_ids": [d["rule_id"]],
            "rule_version": data["schema_version"],
            "attributes": d["attributes"],
            "ignorable": d["ignorable"],
            "confusable": d["confusable"],
            "cases": {},
            "note": "未命中类目规则，使用 G4 通用兜底；调用方应记 category_rule_hit=false，不要把通用规则当作类目规则引用。",
        }

    cid = ids[0]
    chain = _chain(cid)
    c = chain[-1]
    attrs = _merge_attributes(chain)
    return {
        "hit": True,
        "query": query,
        "category_id": c["id"],
        "category_name": c["name"],
        "matched_from": "exact" if n in data["_alias_index"] else "partial",
        "rule_ids": [x["rule_id"] for x in reversed(chain)],
        "rule_version": data["schema_version"],
        "attributes": attrs,
        "ignorable": _merge_list(chain, "ignorable"),
        "confusable": _merge_list(chain, "confusable"),
        "cases": c.get("cases") or chain[0].get("cases") or {},
        "note": "返回的是属性观察清单与检查问句，不含标签结论；标签由模型按规范 G4/G5 判定。",
    }


def render_text(result, max_chars=1600):
    """把查询结果渲染成给模型看的紧凑清单。"""
    lines = []
    if result["hit"]:
        lines.append(f"【类目规则】{result['category_name']}（{result['category_id']}，规则 "
                     f"{'/'.join(result['rule_ids'])}，v{result['rule_version']}）")
    else:
        lines.append("【类目规则】未命中，使用通用兜底规则 DEFAULT-G4（请在其中标注未命中类目）")
    for a in result["attributes"]:
        lines.append(f"- [{a['level']}] {a['name']}（{a['evidence']}）：{a['check']}")
    if result["ignorable"]:
        lines.append("- [可忽略，不参与比对] " + "；".join(result["ignorable"]))
    if result["confusable"]:
        lines.append("- 易混点：")
        for x in result["confusable"]:
            lines.append(f"  · {x}")
    case = result.get("cases") or {}
    if case:
        for k, label in (("pos", "正例(2)"), ("neg1", "反例(1)"), ("neg0", "反例(0)")):
            if case.get(k):
                lines.append(f"- {label}：{case[k]}")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "…（已截断）"
    return text


def validate(path=RULES_PATH):
    """结构与写作规范校验。返回问题列表，空列表表示通过。"""
    problems = []
    try:
        data = load(path)
    except Exception as e:
        return [f"加载失败：{e}"]

    if "defaults" not in data or "attributes" not in data["defaults"]:
        problems.append("缺少 defaults.attributes")

    ids, rule_ids = set(), set()
    for c in data["categories"]:
        cid = c.get("id", "<无 id>")
        if cid in ids:
            problems.append(f"{cid}: id 重复")
        ids.add(cid)
        rid = c.get("rule_id", "<无 rule_id>")
        if rid in rule_ids:
            problems.append(f"{cid}: rule_id 重复")
        rule_ids.add(rid)
        if c.get("parent") and c["parent"] not in {x.get("id") for x in data["categories"]}:
            problems.append(f"{cid}: parent {c['parent']} 不存在")
        if not c.get("aliases"):
            problems.append(f"{cid}: 缺少 aliases，无法被检索")
        attrs = c.get("attributes", [])
        if not attrs:
            problems.append(f"{cid}: 缺少 attributes")
        names = set()
        for a in attrs:
            nm = a.get("name", "<无 name>")
            if nm in names:
                problems.append(f"{cid}/{nm}: 属性名重复")
            names.add(nm)
            if a.get("level") not in VALID_LEVELS:
                problems.append(f"{cid}/{nm}: level 非法（{a.get('level')}）")
            if a.get("evidence") not in VALID_EVIDENCE:
                problems.append(f"{cid}/{nm}: evidence 非法（{a.get('evidence')}）")
            chk = a.get("check", "")
            if not chk.endswith("？"):
                problems.append(f"{cid}/{nm}: check 必须是疑问句（缺失问号）")
            if len(chk) < 8:
                problems.append(f"{cid}/{nm}: check 过于笼统，需写成可执行的检查动作")
            if re.search(r"判\s*[012-]|标签为\s*[012]", chk):
                problems.append(f"{cid}/{nm}: check 里出现了标签结论，规则不得给出判定")
    # 别名不可跨类目冲突
    for key, cids in data["_alias_index"].items():
        if len(set(cids)) > 1:
            problems.append(f"别名 '{key}' 同时命中多个类目: {sorted(set(cids))}")
    return problems


def selftest():
    cases = [
        ("运动鞋", True), ("sneakers", True), ("鞋", True), ("坡跟凉鞋", True),
        ("灯泡", True), ("LED bulb", True), ("枕头", True), ("pillow", True),
        ("手机壳", True), ("keyboard", True), ("墨粉", True), ("白板", True),
        ("空白光盘", True), ("戒指", True), ("安全眼镜", True), ("切片器", True),
        ("座机", True), ("相机包", True),
        ("鞋垫", False), ("电饭煲", False), ("恐龙玩具", False), ("", False),
    ]
    bad = 0
    for q, expect in cases:
        r = lookup(q)
        ok = r["hit"] == expect
        bad += 0 if ok else 1
        print(f"{'✓' if ok else '✗'} {q!r:16s} hit={r['hit']!s:5s} "
              f"{r['category_name'] or '—'} 规则={','.join(r['rule_ids'])}")
    print(f"\n自测：{len(cases)} 例，失败 {bad}")
    return bad


def main():
    ap = argparse.ArgumentParser(description="类目规则查询工具")
    ap.add_argument("query", nargs="?", help="类目名，如 运动鞋 / sneakers")
    ap.add_argument("--text", action="store_true", help="输出给模型看的紧凑清单")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--json", action="store_true", help="强制输出完整 JSON")
    args = ap.parse_args()

    if args.validate:
        p = validate()
        print("\n".join(p) if p else "✓ 规则库校验通过")
        if p:
            sys.exit(1)
        return
    if args.selftest:
        sys.exit(1 if selftest() else 0)
    if not args.query:
        ap.print_help()
        return

    r = lookup(args.query)
    print(render_text(r) if args.text and not args.json else json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
