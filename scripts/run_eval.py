#!/usr/bin/env python3
"""用任意 OpenAI 兼容接口批量跑 eval 子集（默认百炼 DashScope）。

用法：
    export LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1   # 可换成任意 OpenAI 兼容端点
    export LLM_API_KEY=sk-xxx
    python3 scripts/run_eval.py eval_v0 --model qwen3.8-27b [--limit 3]
                                       [--src auto|original|small] [--max-side 1024]
                                       [--out-tag orig1024] [--enable-thinking]

图片选择优先级（--src auto，默认）：
    1) data/<name>/images_original/<哈希>.jpg   （高分辨率原图）
    2) data/<name>/images/<哈希>.jpg            （256px 小图，回退）

送模型前按 --max-side 等比缩小（默认 1024px），缩放结果缓存在 data/<name>/resized_<N>/
（用 macOS 自带 sips，不依赖 Pillow）。裁剪类分析请改读原图，不要读缩放后的副本。

输入：data/<name>/agent_inputs.jsonl（图片路径相对该目录）
输出：data/<name>/outputs_<model>[_<tag>].jsonl（每行 = 输入 + 模型原始回复 + 解析后的 JSON）
"""
import argparse, base64, json, os, subprocess, sys, time, urllib.request, urllib.error

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DOCS = os.path.join(ROOT, "docs")
DATA = os.path.join(ROOT, "data")

# ---------- 接口配置：只认两个环境变量 ----------
# LLM_BASE_URL  OpenAI 兼容的 base url（可以是 .../v1，也可以直接给 .../chat/completions），默认百炼
# LLM_API_KEY   API Key；兼容旧变量 DASHSCOPE_API_KEY
# LLM_JSON_MODE 设为 0 时不再发 response_format={"type":"json_object"}（部分第三方端点不支持）
DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
BASE_URL = (os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
API = BASE_URL if BASE_URL.endswith("/chat/completions") else BASE_URL + "/chat/completions"
IS_DASHSCOPE = "dashscope.aliyuncs.com" in BASE_URL
JSON_MODE = (os.environ.get("LLM_JSON_MODE") or "1").strip() not in ("0", "false", "False", "off")


def get_api_key():
    key = (os.environ.get("LLM_API_KEY") or os.environ.get("DASHSCOPE_API_KEY") or "").strip()
    if not key:
        sys.exit("请先 export LLM_API_KEY（LLM_BASE_URL 可选，默认百炼）")
    return key


ORIG_DIR = "images_original"


def load_system_prompt():
    """从 docs/电商图搜Agent执行Prompt.md 取 System Prompt 正文（第二、三节），并拼上规范全文。"""
    prompt_md = open(os.path.join(DOCS, "电商图搜Agent执行Prompt.md"), encoding="utf-8").read()
    start = prompt_md.index("## 二、System Prompt")
    end = prompt_md.index("## 四、参考示例")
    system = prompt_md[start:end]  # 含第二节执行步骤 + 第三节输出 Schema
    spec = open(os.path.join(DOCS, "电商图搜Agent判定规范.md"), encoding="utf-8").read()
    return system + "\n\n以下是判定规范全文（只读）：\n\n" + spec


def resolve_image(rel_path, base_dir, src, max_side):
    """返回真正要送给模型的图片路径：优先原图，再按 max_side 缩放（带缓存）。"""
    name = os.path.basename(rel_path)
    orig = os.path.join(base_dir, ORIG_DIR, name)
    small = os.path.join(base_dir, rel_path)

    if src == "small":
        path = small
    elif src == "original":
        path = orig if os.path.exists(orig) else small
    else:  # auto
        path = orig if os.path.exists(orig) else small

    if not max_side or not os.path.exists(path):
        return path

    cache_dir = os.path.join(base_dir, f"resized_{max_side}")
    os.makedirs(cache_dir, exist_ok=True)
    out = os.path.join(cache_dir, name)
    if not os.path.exists(out) or os.path.getmtime(path) > os.path.getmtime(out):
        try:
            subprocess.run(["sips", "-Z", str(max_side), path, "--out", out],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            return path  # sips 失败就送原图
    return out


def img_part(rel_path, base_dir, src, max_side, stats):
    p = resolve_image(rel_path, base_dir, src, max_side)
    data = open(p, "rb").read()
    stats["bytes"] += len(data)
    stats["count"] += 1
    b64 = base64.b64encode(data).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


def build_messages(item, base_dir, src, max_side, system_prompt):
    stats = {"count": 0, "bytes": 0}
    content = []
    content.append({"type": "text", "text": "【搜索图】"})
    content.append(img_part(item["search_image"], base_dir, src, max_side, stats))
    prod = item["product"]
    content.append({"type": "text", "text": f"【商品主图】标题：{prod['title']}"})
    content.append(img_part(prod["main_image"], base_dir, src, max_side, stats))
    for i, c in enumerate(prod["carousel_images"][:4], 1):  # 最多带 4 张轮播图控成本
        content.append({"type": "text", "text": f"【轮播图 {i}】"})
        content.append(img_part(c, base_dir, src, max_side, stats))
    if prod["skus"]:
        content.append({"type": "text", "text": "【SKU 信息】" + json.dumps(prod["skus"], ensure_ascii=False)})
    content.append({"type": "text", "text": "bbox：" + json.dumps(item["bbox"]) +
                    "\n请严格按输出 Schema 输出一个 JSON 对象，必须包含全部顶层字段：label, abstain_reason, spec_version, "
                    "subject, subject_judgement, category_rule_hit, rule_refs, attribute_checklist, conflicts, unverified, "
                    "sku_match, rationale。属性比对过程写入 attribute_checklist，不要写进 rationale。"})
    return [{"role": "system", "content": system_prompt}, {"role": "user", "content": content}], stats


def call_api(key, model, messages, enable_thinking=False, retries=3):
    payload = {"model": model, "messages": messages, "temperature": 0, "max_tokens": 4096}
    if IS_DASHSCOPE:  # enable_thinking 是百炼私有参数，别的端点不认
        payload["enable_thinking"] = enable_thinking
    if JSON_MODE:
        payload["response_format"] = {"type": "json_object"}
    data = json.dumps(payload).encode()
    for i in range(retries):
        req = urllib.request.Request(API, data=data,
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode()[:500]
            if e.code in (429, 500, 502, 503) and i < retries - 1:
                time.sleep(3 * (i + 1)); continue
            raise RuntimeError(f"HTTP {e.code}: {body}")
        except urllib.error.URLError as e:
            if i < retries - 1:
                time.sleep(3 * (i + 1)); continue
            raise RuntimeError(f"连接 {API} 失败：{e.reason}")


def extract_json(text):
    """模型回复里可能裹 ```json 代码块，尽量把 JSON 抠出来。"""
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):]
    s, e = t.find("{"), t.rfind("}")
    if s == -1 or e == -1:
        return None
    try:
        return json.loads(t[s:e + 1])
    except json.JSONDecodeError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("subset", help="data/ 下的测试集目录名，如 eval_v0")
    ap.add_argument("--model", default="qwen3.5-35b-a3b")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条")
    ap.add_argument("--src", choices=["auto", "original", "small"], default="auto",
                    help="图片来源：original=原图优先，small=只用 256px 小图")
    ap.add_argument("--max-side", type=int, default=1024, help="送模型前的最大边长，0 表示不缩放")
    ap.add_argument("--out-tag", default="", help="输出文件名后缀，便于区分不同配置的结果")
    ap.add_argument("--enable-thinking", action="store_true")
    args = ap.parse_args()

    key = get_api_key()

    base_dir = os.path.join(DATA, args.subset)
    items = [json.loads(l) for l in open(os.path.join(base_dir, "agent_inputs.jsonl"), encoding="utf-8")]
    if args.limit:
        items = items[: args.limit]
    tag = args.out_tag or (f"{args.src}{args.max_side}")
    out_path = os.path.join(base_dir, f"outputs_{args.model}_{tag}.jsonl")
    done = set()
    if os.path.exists(out_path):
        for l in open(out_path, encoding="utf-8"):
            try:
                done.add(json.loads(l)["pair_id"])
            except Exception:
                pass

    SYSTEM_PROMPT = load_system_prompt()
    n_ok = n_bad = 0
    with open(out_path, "a", encoding="utf-8") as fout:
        for idx, item in enumerate(items, 1):
            if item["pair_id"] in done:
                continue
            t0 = time.time()
            try:
                msgs, stats = build_messages(item, base_dir, args.src, args.max_side, SYSTEM_PROMPT)
                resp = call_api(key, args.model, msgs, args.enable_thinking)
            except Exception as e:
                print(f"[{idx}/{len(items)}] {item['pair_id']} 请求失败：{e}")
                fout.write(json.dumps({"pair_id": item["pair_id"], "error": str(e)}, ensure_ascii=False) + "\n"); fout.flush()
                n_bad += 1
                continue
            msg = resp["choices"][0]["message"]
            parsed = extract_json(msg.get("content") or "")
            rec = {"pair_id": item["pair_id"], "model": resp.get("model"), "usage": resp.get("usage"),
                   "latency_s": round(time.time() - t0, 1), "img": stats,
                   "config": {"src": args.src, "max_side": args.max_side},
                   "raw": msg.get("content"), "parsed": parsed}
            fout.write(json.dumps(rec, ensure_ascii=False) + "\n"); fout.flush()
            if parsed is None:
                n_bad += 1
                print(f"[{idx}/{len(items)}] {item['pair_id']} JSON 解析失败 ({rec['latency_s']}s)")
            else:
                n_ok += 1
                print(f"[{idx}/{len(items)}] {item['pair_id']} label={parsed.get('label')} "
                      f"tokens={rec['usage']['total_tokens']} 图{stats['count']}张/{stats['bytes']//1024}KB "
                      f"({rec['latency_s']}s)")
    print(f"\n完成：合法 {n_ok}，失败 {n_bad} → {out_path}")


if __name__ == "__main__":
    main()
