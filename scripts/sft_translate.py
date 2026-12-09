#!/usr/bin/env python3
"""三步翻译：强模型 + 金标 → 可验证的工具调用轨迹 → SFT 训练样本。

    第 1 步  让强模型（teacher）在「结论已锁定为金标」的前提下，输出结构化观察清单：
            每个属性在哪张图的哪个区域（0~1000 坐标）、两边各看到什么、是同是异。
    第 2 步  把每个区域落成真实的 crop_zoom 调用并执行，拿到裁片；
            再把裁片送回 teacher 做回读（readback）：裁片里到底有没有那个属性。
    第 3 步  程序化校验三条硬规则，任何一条不过整条丢弃：
            V1 引用真实性：证据裁片编号必须真实存在
            V2 双侧证据：每个属性在搜索图和商品图两侧都有裁片且回读确认
            V3 链条闭合：属性判定 → conflicts → label 逻辑一致，且与金标一致
    第 4 步  通过校验的，拼成与 agent_loop 推理时逐字一致的消息序列，带 loss mask。

用法（必须用 python3.13）：
    export LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1   # 任意 OpenAI 兼容端点，可省略
    export LLM_API_KEY=sk-xxx
    python3.13 scripts/sft_translate.py eval_v0 --limit 3
    python3.13 scripts/sft_translate.py eval_v0 --no-readback      # 省一半调用，但放弃 V2 的回读确认
    python3.13 scripts/sft_translate.py eval_v0 --pretty           # 额外输出带缩进的 .json，便于阅读

输入：data/<subset>/agent_inputs.jsonl + gold_template.csv（gold_label / conflict_attributes）
输出：data/<subset>/sft_<teacher>.jsonl，每行：
    {pair_id, gold_label, status: pass|reject, reject_reasons, observations, messages, loss_mask}
另有 data/<subset>/step1_<teacher>.jsonl：第 1 步 teacher 的原始观察清单（含 raw 原文），未经裁剪/回读/校验，便于核查。
断点续跑：输出里已有的 pair_id 一律跳过；要重做某条就把它从输出文件里删掉。
--pretty 另写同名 .json（带缩进的 JSON 数组，模型输出里内嵌的 JSON 字符串已展开），只供阅读；训练请用 .jsonl。
"""
import argparse, csv, json, os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from agent_loop import (COORD_MAX, DATA, DEFAULT_MAX_TOOL_ROUNDS, DEFAULT_TOOLS, ImageBook, append_tool_result,
                        build_user_content, call_api, dump_pretty, extract_json, get_api_key, load_system_prompt,
                        parse_tool_names, read_records, run_tool, seed_images, tool_guide)
import category_rules

VALID_TIERS = {"decisive", "general", "ignore"}
VALID_ROLES = {"same", "diff", "unverified"}
MAX_OBS = 6
MAX_OBS_PER_ROUND = 3  # 一轮工具调用最多打包几条观察（每条 2 张裁片），防止单轮图片过多
READBACK_PROMPT = "你在核对裁片。只回答 JSON：{\"a_contains\": true/false, \"b_contains\": true/false, \"a_desc\": \"一句话\", \"b_desc\": \"一句话\"}。"


# ---------- 金标 ----------

def load_gold(path):
    gold = {}
    if not os.path.exists(path):
        return gold
    for r in csv.DictReader(open(path, encoding="utf-8")):
        label = (r.get("gold_label") or r.get("label_hint") or "").strip()
        if label not in {"-1", "0", "1", "2"}:
            continue
        conflicts = re.split(r"[;；,，|]", r.get("conflict_attributes") or "")
        gold[r["pair_id"]] = {"label": int(label),
                              "conflicts": [c.strip() for c in conflicts if c.strip()]}
    return gold


# ---------- 第 1 步：观察清单 ----------

TEACHER_SYSTEM = """你是电商同款判定的标注员。你会拿到：搜索图、商品主图、轮播图、商品标题，以及**已经确定的金标结论**。

你的任务不是重新判定，而是写出「要得出这个结论，必须看到哪些证据」。结论字段由金标给定，禁止更改。

要求：
1. 每条观察对应一个属性。属性名用简短中文（如 鞋面拼接分区 / 大底纹路 / 配色 / logo 位置）。
2. 每条观察必须给出搜索图区域 region_a 和商品图区域 region_b，格式 [x1, y1, x2, y2]，即区域左上角和右下角，均为 0~1000 的整数坐标，相对各自图片的宽和高（左上角为 0，与 Qwen 的框选坐标一致），且 x2 > x1、y2 > y1。区域要框住属性本身，不要框整张图。
3. image_b 写商品侧用哪张图（M / V1 / V2 / V3 / V4）。
4. role 只有三种：same（两边一致）、diff（两边不同）、unverified（至少一侧不可见）。role=unverified 时，不可见的那一侧 region 填 [0, 0, 0, 0]。
5. tier 只有三种：decisive（决定性）/ general（一般）/ ignore（可忽略）。
6. obs_a / obs_b 只写你在图上**真实看到**的内容，各一句话，不要推测。
7. 观察条数 3~6 条。label=2 时不得出现 diff；label=1 时至少一条 diff 且必须覆盖金标列出的冲突属性；label=0 时 same_subject 为 false，且至少一条 decisive 的 diff 描述主体差异。
8. 只用图里真实可见的东西。图里看不见的属性标 unverified，不要编造。

严格输出一个 JSON 对象：
{"same_subject": true/false, "category": "类目名", "observations": [
  {"attribute": "...", "tier": "decisive", "role": "same", "image_b": "M",
   "region_a": [100, 200, 400, 600], "region_b": [100, 200, 400, 600],
   "obs_a": "...", "obs_b": "..."}
]}"""


def teacher_prompt_content(item, gold_label, gold_conflicts):
    prod = item["product"]
    head = (f"商品标题：{prod['title']}\n"
            f"金标结论：label={gold_label}（0 不同商品 / 1 同主体但属性不完全相同 / 2 同主体且属性完全相同）\n")
    if gold_conflicts:
        head += "金标给出的冲突属性（label=1 时 diff 观察必须覆盖这些）：" + "、".join(gold_conflicts) + "\n"
    if prod.get("skus"):
        head += "SKU 信息：" + json.dumps(prod["skus"], ensure_ascii=False) + "\n"
    head += "\n请输出观察清单 JSON。"
    return head


def ask_teacher(key, teacher, item, base_dir, gold_label, gold_conflicts):
    """返回 (observations, meta)；失败抛异常。"""
    book = ImageBook(base_dir, item["pair_id"])
    content = build_user_content(item, base_dir, book)  # 与推理时完全相同的图文排列
    # 把最后的「请按 Schema 输出」提示换成观察清单指令
    content = [c for c in content if not (c.get("type") == "text" and "请按输出 Schema" in c.get("text", ""))]
    content.append({"type": "text", "text": teacher_prompt_content(item, gold_label, gold_conflicts)})
    resp = call_api(key, teacher, [{"role": "system", "content": TEACHER_SYSTEM},
                                   {"role": "user", "content": content}], None)
    text = resp["choices"][0]["message"].get("content") or ""
    parsed = extract_json(text)
    if not parsed or not isinstance(parsed.get("observations"), list):
        raise ValueError("teacher 未返回合法观察清单")
    obs = [o for o in parsed["observations"] if isinstance(o, dict) and o.get("attribute")][:MAX_OBS]
    return obs, {"same_subject": parsed.get("same_subject"), "category": (parsed.get("category") or "").strip(),
                  "observations_raw": obs, "raw": text, "usage": resp.get("usage")}


# ---------- 第 2 步：落成工具调用 + 回读 ----------

def _corners_to_xywh(r):
    """teacher 按两角 [x1,y1,x2,y2] 给 0~1000 坐标；转成 crop_zoom 需要的 [x,y,w,h]（同一刻度）。非法返回 None。"""
    if not (isinstance(r, (list, tuple)) and len(r) == 4
            and all(isinstance(v, (int, float)) for v in r)):
        return None
    x1, y1, x2, y2 = r
    if not all(0 <= v <= COORD_MAX for v in r):
        return None
    if x2 - x1 < COORD_MAX * 0.02 or y2 - y1 < COORD_MAX * 0.02:
        return None
    return [x1, y1, x2 - x1, y2 - y1]


def _is_zero_region(r):
    return isinstance(r, (list, tuple)) and len(r) == 4 and all(isinstance(v, (int, float)) and abs(v) < 1e-9 for v in r)


def materialize(item, base_dir, obs, book):
    """给每条观察生成裁片。某一侧全零坐标 = 该侧不可见，role 强制改为 unverified（只裁可见的一侧）。
    返回带 region_a/region_b（已转 xywh 或 None）、crop_a/crop_b、crop_error 的观察列表。"""
    out = []
    for o in obs:
        rec = dict(o)
        rec["region_a"] = None if _is_zero_region(o.get("region_a")) else _corners_to_xywh(o.get("region_a"))
        rec["region_b"] = None if _is_zero_region(o.get("region_b")) else _corners_to_xywh(o.get("region_b"))
        rec["crop_a"] = rec["crop_b"] = None
        rec["tier"] = o.get("tier") if o.get("tier") in VALID_TIERS else "general"
        rec["role"] = o.get("role") if o.get("role") in VALID_ROLES else "unverified"
        invisible = [s for s, k in (("搜索图", "region_a"), ("商品图", "region_b")) if _is_zero_region(o.get(k))]
        if invisible and rec["role"] != "unverified":
            rec["role_fixed"] = f"role 由 {rec['role']} 改为 unverified（{'、'.join(invisible)}侧不可见）"
            rec["role"] = "unverified"
        img_b = str(o.get("image_b") or "M").strip().upper()
        unverified = rec["role"] == "unverified"
        if not rec["region_a"] and not rec["region_b"]:
            rec["crop_error"] = "两侧区域均非法"
        elif not rec["region_a"] and not unverified:
            rec["crop_error"] = "region_a 非法"
        elif not rec["region_b"] and not unverified:
            rec["crop_error"] = "region_b 非法"
        elif rec["region_b"] and not book.get(img_b):
            rec["crop_error"] = f"商品侧图片编号 {img_b} 不存在"
        else:
            rec["image_b"] = img_b
            if rec["region_a"]:
                t, n = run_tool("crop_zoom", {"image_id": "S", "x": rec["region_a"][0], "y": rec["region_a"][1],
                                              "w": rec["region_a"][2], "h": rec["region_a"][3], "zoom": 2}, book)
                rec["crop_a"] = n
                if not n:
                    rec["crop_error"] = t
            if rec["region_b"] and not rec.get("crop_error"):
                t, n = run_tool("crop_zoom", {"image_id": img_b, "x": rec["region_b"][0], "y": rec["region_b"][1],
                                              "w": rec["region_b"][2], "h": rec["region_b"][3], "zoom": 2}, book)
                rec["crop_b"] = n
                if not n:
                    rec["crop_error"] = t
        out.append(rec)
    return out


def readback(key, teacher, o, book):
    """把裁片送回 teacher，确认裁片里确实包含该属性。单侧可见的只核对那一侧。"""
    sides = [(s, iid) for s, iid in (("A", o["crop_a"]), ("B", o["crop_b"])) if iid]
    text = f"属性：{o['attribute']}。图 A 为搜索图裁片，图 B 为商品图裁片。\n{READBACK_PROMPT}"
    if len(sides) == 1:
        text = (f"属性：{o['attribute']}。只给你一张裁片，对应图 A。\n"
                "只回答 JSON：{\"a_contains\": true/false, \"b_contains\": null, \"a_desc\": \"一句话\", \"b_desc\": null}。")
    content = [{"type": "text", "text": text}]
    for s, iid in sides:
        content.append({"type": "text", "text": f"【{iid}】"})
        content.append({"type": "image_url", "image_url": {"url": book.data_url(iid)}})
    resp = call_api(key, teacher, [{"role": "user", "content": content}], None)
    parsed = extract_json(resp["choices"][0]["message"].get("content") or "")
    if not parsed:
        return {"ok": False, "error": "回读未返回合法 JSON"}
    ok = all(bool(parsed.get(f"{s.lower()}_contains")) for s, _ in sides)
    return {"ok": ok, **{k: parsed.get(k) for k in ("a_contains", "b_contains", "a_desc", "b_desc")}}


# ---------- 第 3 步：校验 ----------

def validate(gold_label, gold_conflicts, obs, meta, use_readback, known_ids):
    reasons = []
    live = [o for o in obs if not o.get("crop_error")]
    # V1 引用真实性：证据裁片编号必须真实存在于台账（unverified 的不可见侧允许为空）
    bad = [o["attribute"] for o in live
           if any(o.get(k) and o[k] not in known_ids for k in ("crop_a", "crop_b"))]
    if bad:
        reasons.append("V1: 证据裁片编号不存在 " + "、".join(bad))
    # V2 双侧证据：same/diff 必须两侧都有裁片；unverified 至少一侧
    if any(not o.get("crop_a") or not o.get("crop_b") for o in live if o.get("role") != "unverified"):
        reasons.append("V2: same/diff 观察缺少单侧裁片")
    if any(not o.get("crop_a") and not o.get("crop_b") for o in live):
        reasons.append("V2: 观察没有任何裁片")
    if use_readback and any(not o.get("readback", {}).get("ok") for o in live):
        reasons.append("V2: 回读未确认裁片包含该属性")
    diffs = [o for o in live if o.get("role") == "diff" and o.get("tier") in ("decisive", "general")]
    if any(o.get("role") not in VALID_ROLES or o.get("tier") not in VALID_TIERS for o in live):
        reasons.append("V3: role/tier 取值非法")
    # V3 链条闭合
    if gold_label == 2 and diffs:
        reasons.append("V3: label=2 但存在 diff 观察")
    if gold_label == 1 and not diffs:
        reasons.append("V3: label=1 但没有 diff 观察")
    if gold_label == 1 and meta.get("same_subject") is not True:
        reasons.append("V3: label=1 但 same_subject 不为 true")
    if gold_label in (0,) and meta.get("same_subject") is not False:
        reasons.append("V3: label=0 但 same_subject 不为 false")
    if gold_label == 0 and not any(o.get("tier") == "decisive" for o in diffs):
        reasons.append("V3: label=0 但没有 decisive 级主体差异")
    if gold_label == 1 and gold_conflicts:
        names = " ".join(o["attribute"] for o in diffs)
        missing = [c for c in gold_conflicts if c not in names]
        if missing:
            reasons.append("V3: diff 观察未覆盖金标冲突属性 " + "、".join(missing))
    if gold_label in (1, 2) and len(live) < 3:
        reasons.append("V3: 有效观察少于 3 条")
    return reasons


# ---------- 第 4 步：拼 SFT 消息 ----------

STATUS = {"same": "match", "diff": "conflict", "unverified": None}


def build_final_json(item, gold_label, obs, meta, rules):
    prod = item["product"]
    cat = meta.get("category") or ""
    checklist, conflicts, unverified = [], [], []
    for o in obs:
        status = STATUS.get(o.get("role"))
        if status is None:
            status = f"unverified_{o.get('tier', 'general')}"
            unverified.append({"attribute": o["attribute"], "tier": o.get("tier", "general")})
        checklist.append({"attribute": o["attribute"], "tier": o.get("tier", "general"),
                          "search_image_obs": o.get("obs_a", ""), "product_obs": o.get("obs_b", ""),
                          "status": status, "evidence_refs": [c for c in (o.get("crop_a"), o.get("crop_b")) if c]})
        if o.get("role") == "diff":
            conflicts.append({"attribute": o["attribute"], "search": o.get("obs_a", ""), "product": o.get("obs_b", "")})
    same = meta.get("same_subject")
    subject_basis = "使用用户提供的 bbox" if item.get("bbox") else "取画面中最显著主体"
    if gold_label == 2:
        rationale = f"同主体（{cat}）；" + "、".join(f"{o['attribute']}一致" for o in obs if o["role"] == "same")
        rationale += "；无冲突属性"
        if unverified:
            rationale += f"；{len(unverified)} 项属性不可验证，按 G5 不构成降级依据"
        rationale += "；判 2。"
    elif gold_label == 1:
        rationale = (f"同主体（{cat}）；" + "、".join(f"{o['attribute']}一致" for o in obs if o["role"] == "same")
                     + "；冲突属性：" + "、".join(c["attribute"] for c in conflicts) + "；判 1。")
    else:
        rationale = f"主体不同（{cat}）；" + "；".join(f"{o['attribute']}：{o.get('obs_a', '')} vs {o.get('obs_b', '')}"
                                               for o in obs if o["role"] == "diff") + "；判 0。"
    return {
        "label": gold_label, "abstain_reason": None, "spec_version": "v1.0",
        "subject": {"source": "bbox" if item.get("bbox") else "inferred", "selected_basis": subject_basis,
                    "category": cat, "description": ""},
        "subject_judgement": {"same_subject": same, "product_category": cat, "basis": "类别与用途一致" if same else "类别或用途不同"},
        "category_rule_hit": bool(rules and rules.get("hit")),
        "rule_refs": (["G0", "G4", "G9"] + list(rules.get("rule_ids", [])) if rules and rules.get("hit")
                      else ["G0", "G4", "G9"]),
        "attribute_checklist": checklist, "conflicts": conflicts, "unverified": unverified,
        "sku_match": {"matched_sku_index": None, "basis": "商品无 SKU 信息" if not prod.get("skus") else "未命中"},
        "rationale": rationale,
    }


def build_messages(item, base_dir, gold_label, obs, meta, rules, system_prompt, tool_names, max_tool_rounds,
                   gold_conflicts=(), teacher_note=None):
    """与 agent_loop.run_one 的消息排列逐字一致：assistant tool_calls → tool → (图片走 user)。
    只会生成 tool_names 里已装工具的调用（未装 lookup_category_rules 就不写查规则那一轮）。
    落盘时不内嵌 base64，图片只写 img:<id> 引用，路径见返回的 image_map（训练 loader 自行替换）。"""
    book = ImageBook(base_dir, item["pair_id"])
    book.embed = False
    messages = [{"role": "system", "content": system_prompt},
                {"role": "user", "content": build_user_content(item, base_dir, book)}]
    # 先查类目规则（仅当该工具已装；和推理时的典型轨迹一致）
    if meta.get("category") and "lookup_category_rules" in tool_names:
        args = {"query": meta["category"]}
        text, _ = run_tool("lookup_category_rules", args, book)
        messages.append({"role": "assistant", "content": f"先查「{meta['category']}」的属性清单。",
                         "tool_calls": [{"id": "call_rules", "type": "function",
                                         "function": {"name": "lookup_category_rules",
                                                      "arguments": json.dumps(args, ensure_ascii=False)}}]})
        append_tool_result(messages, book, "call_rules", text, None)
    # 工具轮数必须与推理预算一致：lookup 占 1 轮，其余轮次给裁剪。装不下就每轮多打包几条观察，
    # 仍装不下才裁掉末尾观察并重算证据链（链条断了由调用方拒绝）。
    live = [o for o in obs if o.get("crop_a") or o.get("crop_b")]
    lookup_rounds = 1 if ("lookup_category_rules" in tool_names and meta.get("category")) else 0
    per_round = 1
    while (lookup_rounds + -(-len(live) // per_round) > max_tool_rounds
           and per_round < min(len(live), MAX_OBS_PER_ROUND)):
        per_round += 1
    if lookup_rounds + -(-len(live) // per_round) > max_tool_rounds:
        live = live[: (max_tool_rounds - lookup_rounds) * per_round]
        known = set(book.paths) | {o.get(k) for o in live for k in ("crop_a", "crop_b") if o.get(k)}
        reasons = validate(gold_label, list(gold_conflicts), live, meta, False, known)
        if reasons:
            raise ValueError("轮数预算内放不下完整证据链：" + "；".join(reasons))
        obs = live
    rounds = [live[i:i + per_round] for i in range(0, len(live), per_round)]
    for r, group in enumerate(rounds, 1):
        calls = []
        for i, o in enumerate(group, 1):
            for side, iid, reg in (("a", "S", o.get("region_a")), ("b", o.get("image_b", "M"), o.get("region_b"))):
                if reg:
                    calls.append((f"call_{r}_{i}{side}", "crop_zoom",
                                  {"image_id": iid, "x": reg[0], "y": reg[1], "w": reg[2], "h": reg[3], "zoom": 2}))
        attrs = "、".join(f"「{o['attribute']}」" for o in group)
        messages.append({"role": "assistant", "content": f"放大比对{attrs}。",
                         "tool_calls": [{"id": cid, "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(a, ensure_ascii=False)}}
                                        for cid, name, a in calls]})
        for cid, name, a in calls:
            text, nid = run_tool(name, a, book)
            append_tool_result(messages, book, cid, text, nid)
    tool_rounds = lookup_rounds + len(rounds)
    # 终局
    final = build_final_json(item, gold_label, obs, meta, rules)
    messages.append({"role": "assistant", "content": json.dumps(final, ensure_ascii=False)})
    mask = [1 if m["role"] == "assistant" else 0 for m in messages]
    image_map = {k: os.path.relpath(v, base_dir) for k, v in book.paths.items()}
    return messages, mask, final, image_map, tool_rounds


# ---------- 主流程 ----------

def translate_one(item, gold, base_dir, key, teacher, use_readback):
    label = gold["label"]
    obs, meta = ask_teacher(key, teacher, item, base_dir, label, gold["conflicts"])
    book = ImageBook(base_dir, item["pair_id"])
    seed_images(item, base_dir, book)
    obs = materialize(item, base_dir, obs, book)
    # 裁片失败的观察直接剔除，后续回读与链条校验只在存活观察上做；剔除情况记在 dropped 里
    dropped = [{"attribute": o["attribute"], "reason": o["crop_error"]} for o in obs if o.get("crop_error")]
    obs = [o for o in obs if not o.get("crop_error")]
    if use_readback:
        for o in obs:
            o["readback"] = readback(key, teacher, o, book)
        # 回读没确认的观察同样剔除，再在剩余观察上重算链条
        failed = [o for o in obs if not o["readback"].get("ok")]
        dropped += [{"attribute": o["attribute"], "reason": "回读未确认：" + json.dumps(o["readback"], ensure_ascii=False)[:120]}
                    for o in failed]
        obs = [o for o in obs if o["readback"].get("ok")]
    reasons = validate(label, gold["conflicts"], obs, meta, use_readback, book.paths)
    rules = category_rules.lookup(meta["category"]) if meta.get("category") else None
    return {"label": label, "observations": obs, "dropped": dropped, "meta": meta, "rules": rules,
            "status": "reject" if reasons else "pass", "reject_reasons": reasons}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("subset")
    ap.add_argument("--teacher", default="qwen3.8-27b", help="强模型，负责写观察清单和回读")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-readback", action="store_true", help="跳过裁片回读（省一半 teacher 调用，放弃 V2 的回读确认）")
    ap.add_argument("--tools", default=",".join(DEFAULT_TOOLS),
                    help="学生侧装载的工具，逗号分隔；生成的轨迹只包含这些工具的调用。必须包含 crop_zoom")
    ap.add_argument("--max-tool-rounds", type=int, default=DEFAULT_MAX_TOOL_ROUNDS,
                    help="学生侧最大工具轮数，轨迹必须在此预算内")
    ap.add_argument("--out-tag", default="")
    ap.add_argument("--pretty", action="store_true",
                    help="额外输出同名 .json（带缩进的 JSON 数组，内嵌 JSON 已展开），只供阅读")
    args = ap.parse_args()

    key = get_api_key()
    try:
        tool_names = parse_tool_names(args.tools)
    except ValueError as e:
        sys.exit(str(e))
    if "crop_zoom" not in tool_names:
        sys.exit("--tools 必须包含 crop_zoom：观察清单靠裁片落地")

    base_dir = os.path.join(DATA, args.subset)
    items = [json.loads(l) for l in open(os.path.join(base_dir, "agent_inputs.jsonl"), encoding="utf-8")]
    if args.limit:
        items = items[: args.limit]
    gold = load_gold(os.path.join(base_dir, "gold_template.csv"))

    out_path = os.path.join(base_dir, f"sft_{args.teacher}{('_' + args.out_tag) if args.out_tag else ''}.jsonl")
    step1_path = os.path.join(base_dir, f"step1_{args.teacher}{('_' + args.out_tag) if args.out_tag else ''}.jsonl")
    records = read_records(out_path)
    done = {r["pair_id"] for r in records}  # 输出里已有的 pair 一律跳过（含失败的）
    pretty_path = dump_pretty(out_path, records) if args.pretty else None

    system_prompt = load_system_prompt() + tool_guide(tool_names, args.max_tool_rounds)
    n_pass = n_reject = n_err = 0
    with open(out_path, "a", encoding="utf-8") as fout, open(step1_path, "a", encoding="utf-8") as fstep1:
        for idx, item in enumerate(items, 1):
            pid = item["pair_id"]
            if pid in done:
                continue
            tag = f"[{idx}/{len(items)}] {pid}"
            if pid not in gold:
                print(f"{tag} 无金标，跳过")
                continue
            t0 = time.time()
            try:
                res = translate_one(item, gold[pid], base_dir, key, args.teacher, not args.no_readback)
            except Exception as e:
                print(f"{tag} 失败：{e}")
                err = {"pair_id": pid, "status": "error", "error": str(e)}
                records.append(err)
                fout.write(json.dumps(err, ensure_ascii=False) + "\n")
                fout.flush()
                if args.pretty:
                    dump_pretty(out_path, records)
                n_err += 1
                continue
            # 第 1 步中间结果单独落盘：teacher 的原始观察清单（未经裁剪/回读/校验）
            meta = res["meta"]
            step1_rec = {"pair_id": pid, "gold_label": res["label"],
                         "same_subject": meta.get("same_subject"), "category": meta.get("category"),
                         "observations": meta.get("observations_raw"), "raw": meta.get("raw"),
                         "usage": meta.get("usage")}
            fstep1.write(json.dumps(step1_rec, ensure_ascii=False) + "\n")
            fstep1.flush()
            rec = {"pair_id": pid, "gold_label": res["label"], "status": res["status"],
                   "reject_reasons": res["reject_reasons"], "dropped": res["dropped"],
                   "observations": res["observations"],
                   "config": {"tools": tool_names, "max_tool_rounds": args.max_tool_rounds},
                   "latency_s": round(time.time() - t0, 1)}
            if res["status"] == "pass":
                try:
                    messages, mask, final, image_map, tool_rounds = build_messages(
                        item, base_dir, res["label"], res["observations"], res["meta"], res["rules"],
                        system_prompt, tool_names, args.max_tool_rounds, gold[pid]["conflicts"])
                except ValueError as e:  # 轮数预算内放不下完整证据链
                    res["status"], res["reject_reasons"] = "reject", [str(e)]
                    rec["status"], rec["reject_reasons"] = res["status"], res["reject_reasons"]
                else:
                    rec["messages"], rec["loss_mask"], rec["final"] = messages, mask, final
                    rec["image_map"], rec["tool_rounds"] = image_map, tool_rounds
            if res["status"] == "pass":
                n_pass += 1
            else:
                n_reject += 1
            records.append(rec)
            fout.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fout.flush()
            if args.pretty:
                dump_pretty(out_path, records)
            dropped_s = f"，剔除 {len(res['dropped'])} 条" if res["dropped"] else ""
            print(f"{tag} {res['status'].upper()}  观察 {len(res['observations'])} 条{dropped_s}"
                  f"{'' if res['status'] == 'pass' else '｜' + '；'.join(res['reject_reasons'])} ({rec['latency_s']}s)")
    print(f"\n完成：通过 {n_pass}，拒绝 {n_reject}，失败 {n_err} → {out_path}")
    print(f"第 1 步观察清单中间结果 → {step1_path}")
    if pretty_path:
        print(f"便于阅读的版本 → {pretty_path}")


if __name__ == "__main__":
    main()
