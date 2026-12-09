#!/usr/bin/env python3
"""最小 agent loop：多轮工具调用 + trace 落盘。

用法（必须用 python3.13，它带 Pillow）：
    export LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1   # 任意 OpenAI 兼容端点
    export LLM_API_KEY=sk-xxx
    python3.13 scripts/agent_loop.py eval_v0 --limit 3                       # 默认只装 crop_zoom，最多 3 轮工具
    python3.13 scripts/agent_loop.py eval_v0 --tools crop_zoom,lookup_category_rules --max-tool-rounds 5
    python3.13 scripts/agent_loop.py eval_v0 --no-tools                       # 消融基线
    python3.13 scripts/agent_loop.py eval_v0 --pretty                         # 额外输出带缩进的 .json，便于阅读
    python3.13 scripts/agent_loop.py eval_v0 --show-stream                    # 把流式增量实时打出来
    python3.13 scripts/agent_loop.py eval_v0 --no-stream                      # 关掉流式，改回一次性 JSON

请求默认走 stream=True（SSE）：文本增量边到边收，tool_calls 的 arguments 分片按 index 累积拼好，
收完仍还原成普通 response 的 dict，下游逻辑不用改。

输出：data/<subset>/traces_<model>_<tag>.jsonl，每行一个 pair 的完整轨迹（含本次 tools / max_tool_rounds）。
断点续跑：只跳过「parsed 非空」的行，失败的会重试。
--pretty 另写同名 .json（带缩进的 JSON 数组，模型输出里内嵌的 JSON 字符串已展开），只供阅读。

可插拔工具：见 TOOL_REGISTRY。新增工具只需写一个 handler 并登记，然后在 --tools 里加上名字。
刻意不做的事：并发、重试策略、schema 深度校验、缓存命中统计。
"""
import argparse, base64, io, json, os, sys, time, urllib.request, urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_eval import load_system_prompt, ROOT, DATA, API, IS_DASHSCOPE, JSON_MODE, get_api_key  # 复用，不重复实现
import category_rules

from PIL import Image

ORIG_DIR = "images_original"
MAX_SIDE = 1024  # 送模型的最大边长

DEFAULT_TOOLS = ["crop_zoom"]   # 默认只装切图工具
DEFAULT_MAX_TOOL_ROUNDS = 3     # 默认最多 3 轮工具调用
COORD_MAX = 1000                # 坐标上限：坐标为相对图片宽高的 0~COORD_MAX，与 Qwen 系列的定位坐标对齐


def read_records(path):
    """读出输出文件里已有的记录（断点续跑用）。"""
    records = []
    if os.path.exists(path):
        for l in open(path, encoding="utf-8"):
            try:
                records.append(json.loads(l))
            except Exception:
                pass
    return records


def expand_embedded_json(value):
    """把模型输出的、以字符串形式嵌套的 JSON（工具参数、最终判定）展开成结构，便于阅读。"""
    if isinstance(value, str):
        s = value.strip()
        if s[:1] in "[{" and s[-1:] in "]}":
            try:
                return expand_embedded_json(json.loads(s))
            except ValueError:
                pass
        return value
    if isinstance(value, list):
        return [expand_embedded_json(v) for v in value]
    if isinstance(value, dict):
        return {k: expand_embedded_json(v) for k, v in value.items()}
    return value


def dump_pretty(jsonl_path, records):
    """--pretty：把全部记录整份重写成带缩进的 JSON 数组，只供阅读；训练和续跑仍以 .jsonl 为准。"""
    path = jsonl_path[:-len(".jsonl")] + ".json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump([expand_embedded_json(r) for r in records], f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path


# ---------- 图片台账 ----------

class ImageBook:
    """编号 -> 本地路径。送模型前统一缩到 MAX_SIDE。"""

    def __init__(self, base_dir, work_subdir=None):
        self.base_dir = base_dir
        self.paths = {}
        self.embed = True  # False 时 data_url 只返回 img:<id> 引用，供 SFT 数据落盘用
        self.work = os.path.join(base_dir, "work", work_subdir) if work_subdir else os.path.join(base_dir, "work")
        os.makedirs(self.work, exist_ok=True)
        self._seq = 0

    def add(self, img_id, path):
        self.paths[img_id] = path
        return img_id

    def new_id(self, prefix):
        self._seq += 1
        return f"{prefix}{self._seq}"

    def get(self, img_id):
        p = self.paths.get(str(img_id).strip().upper())
        if not p or not os.path.exists(p):
            return None
        return p

    def put(self, img_id, im):
        p = os.path.join(self.work, f"{img_id}.jpg")
        im.convert("RGB").save(p, quality=92)
        self.paths[img_id] = p
        return p

    def data_url(self, img_id):
        p = self.get(img_id)
        if not p:
            return None
        if not self.embed:
            return f"img:{img_id}"
        im = Image.open(p)
        if max(im.size) > MAX_SIDE:
            im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=90)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


# ---------- 工具实现 ----------

def tool_crop_zoom(book, a):
    p = book.get(a["image_id"])
    if not p:
        return "失败：找不到图片编号 " + str(a.get("image_id")), None
    im = Image.open(p).convert("RGB")
    W, H = im.size
    k = COORD_MAX  # 坐标是相对宽高的 0~1000，先换成像素比例
    x, y = float(a["x"]) / k, float(a["y"]) / k
    w, h = float(a["w"]) / k, float(a["h"]) / k
    if w <= 0 or h <= 0:
        return "失败：w/h 必须大于 0", None
    box = (int(x * W), int(y * H), int((x + w) * W), int((y + h) * H))
    box = (max(0, box[0]), max(0, box[1]), min(W, box[2]), min(H, box[3]))
    if box[2] - box[0] < 8 or box[3] - box[1] < 8:
        return "失败：裁剪区域太小", None
    im = im.crop(box)
    zoom = float(a.get("zoom", 2) or 2)
    if zoom > 1:
        tw = min(int(im.width * zoom), MAX_SIDE)
        th = int(im.height * tw / im.width)
        im = im.resize((tw, th), Image.LANCZOS)
    nid = book.new_id("Z")
    book.put(nid, im)
    return f"已裁剪，新图片编号 {nid}（原图 {W}x{H} 的 {box} 区域）", nid


def tool_compose_compare(book, a):
    pa, pb = book.get(a["image_id_a"]), book.get(a["image_id_b"])
    if not pa or not pb:
        return "失败：图片编号不存在", None
    ia, ib = Image.open(pa).convert("RGB"), Image.open(pb).convert("RGB")
    H = min(768, ia.height, ib.height)
    ia = ia.resize((max(1, int(ia.width * H / ia.height)), H), Image.LANCZOS)
    ib = ib.resize((max(1, int(ib.width * H / ib.height)), H), Image.LANCZOS)
    gap = 8
    canvas = Image.new("RGB", (ia.width + gap + ib.width, H), "white")
    canvas.paste(ia, (0, 0))
    canvas.paste(ib, (ia.width + gap, 0))
    nid = book.new_id("P")
    book.put(nid, canvas)
    note = (f"{a['image_id_a']} 在左，{a['image_id_b']} 在右，已缩放到等高 {H}px。"
            "绝对尺寸差异不再保留，不能据此判断大小。")
    return note, nid


def tool_lookup_category_rules(book, a):
    res = category_rules.lookup(str(a.get("query", "")))
    return category_rules.render_text(res), None


# ---------- 可插拔工具注册表 ----------
# 每个工具三项：spec（给模型的 JSON Schema）、guide（写进 system prompt 的使用提示）、handler(book, args) -> (文本, 新图编号或 None)。
# 所有 handler 统一签名 (book, args)，方便按名字直接查表调用。

TOOL_REGISTRY = {
    "crop_zoom": {
        "spec": {
            "type": "function",
            "function": {
                "name": "crop_zoom",
                "description": "从指定图片裁出一块区域并放大，返回新图片编号。用于看清细节。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "image_id": {"type": "string", "description": "图片编号，如 S / M / V1"},
                        "x": {"type": "integer", "minimum": 0, "maximum": COORD_MAX,
                          "description": "裁剪框左上角横坐标，0~1000 的整数，相对图片宽/高"},
                        "y": {"type": "integer", "minimum": 0, "maximum": COORD_MAX,
                          "description": "裁剪框左上角纵坐标，0~1000 的整数，相对图片高"},
                        "w": {"type": "integer", "minimum": 0, "maximum": COORD_MAX,
                          "description": "裁剪框宽度，0~1000 的整数，相对图片宽"},
                        "h": {"type": "integer", "minimum": 0, "maximum": COORD_MAX,
                          "description": "裁剪框高度，0~1000 的整数，相对图片高"},
                        "zoom": {"type": "number", "description": "放大倍数，1~4，默认 2"},
                    },
                    "required": ["image_id", "x", "y", "w", "h"],
                },
            },
        },
        "guide": "- 需要看清细节（材质、接口、文字、花纹）时用 crop_zoom，可以连续用，每次放大一块区域。坐标 x/y/w/h 为 0~1000 的整数，相对图片的宽和高（左上角为 0），与 Qwen 的框选坐标一致。",
        "handler": tool_crop_zoom,
    },
    "compose_compare": {
        "spec": {
            "type": "function",
            "function": {
                "name": "compose_compare",
                "description": "把两张图等比缩放到同一高度后左右并排，返回新图片编号。只用于对比结构、版型、轮廓。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "image_id_a": {"type": "string"},
                        "image_id_b": {"type": "string"},
                    },
                    "required": ["image_id_a", "image_id_b"],
                },
            },
        },
        "guide": "- 需要对比结构/版型/轮廓时用 compose_compare，把两张图并排。",
        "handler": tool_compose_compare,
    },
    "lookup_category_rules": {
        "spec": {
            "type": "function",
            "function": {
                "name": "lookup_category_rules",
                "description": "按类目名查该看哪些属性、各自重要程度。只返回规则，不返回判定结论。",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "类目名，如 运动鞋 / 马克杯"}},
                    "required": ["query"],
                },
            },
        },
        "guide": "- 不确定这个类目该比哪些属性时，用 lookup_category_rules 查。",
        "handler": tool_lookup_category_rules,
    },
}


def parse_tool_names(text):
    """'crop_zoom,lookup_category_rules' -> ['crop_zoom', 'lookup_category_rules']；未知名字直接报错。"""
    names = [n.strip() for n in (text or "").split(",") if n.strip()]
    unknown = [n for n in names if n not in TOOL_REGISTRY]
    if unknown:
        raise ValueError(f"未知工具 {unknown}，可用：{', '.join(TOOL_REGISTRY)}")
    return names


def tool_specs(names):
    return [TOOL_REGISTRY[n]["spec"] for n in names]


def tool_guide(names, max_tool_rounds):
    """按已装工具生成 system prompt 里的「工具使用」段。工具集变了，提示随之变，保证训练/推理一致。"""
    if not names:
        return ""
    lines = [f"- {TOOL_REGISTRY[n]['guide']}" for n in names]
    return ("\n\n## 工具使用\n"
            "你可以调用工具取证，但**不是必须**。图片已经按【S】搜索图、【M】商品主图、【V1..V4】轮播图的编号给你了。\n"
            + "\n".join(lines) +
            f"\n工具调用最多 {max_tool_rounds} 轮。拿到足够证据就直接输出最终 JSON，不要为了用工具而用工具。")


def run_tool(name, args, book):
    entry = TOOL_REGISTRY.get(name)
    if not entry:
        return f"失败：未知工具 {name}", None
    try:
        return entry["handler"](book, args)
    except Exception as e:
        return f"失败：{type(e).__name__}: {e}", None


# ---------- 消息构造 ----------

def resolve(rel, base_dir):
    name = os.path.basename(rel)
    orig = os.path.join(base_dir, ORIG_DIR, name)
    return orig if os.path.exists(orig) else os.path.join(base_dir, rel)


def append_tool_result(messages, book, tool_call_id, text, new_image_id):
    """把一次工具调用结果回注到 messages。推理与 SFT 数据构造必须共用这一段，保证序列化一致。"""
    messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": text})
    if new_image_id:  # 图片型结果必须回注为 user 消息，tool role 放不了图
        messages.append({"role": "user", "content": [
            {"type": "text", "text": f"【{new_image_id}】{text}"},
            {"type": "image_url", "image_url": {"url": book.data_url(new_image_id)}}]})


def seed_images(item, base_dir, book):
    """把输入图登记到台账并编号：S 搜索图、M 主图、V1..V4 轮播图。推理与 SFT 构造共用。"""
    prod = item["product"]
    book.add("S", resolve(item["search_image"], base_dir))
    book.add("M", resolve(prod["main_image"], base_dir))
    for i, c in enumerate(prod.get("carousel_images", [])[:4], 1):
        book.add(f"V{i}", resolve(c, base_dir))
    return ["S", "M"] + [f"V{i}" for i in range(1, min(len(prod.get("carousel_images", [])), 4) + 1)]


def build_user_content(item, base_dir, book):
    """把输入拼成带编号的图文消息；返回 (content, 标签清单)。"""
    seed_images(item, base_dir, book)
    content, labels = [], []

    def push(iid, extra=""):
        labels.append(iid)
        content.append({"type": "text", "text": f"【{iid}】{extra}"})
        content.append({"type": "image_url", "image_url": {"url": book.data_url(iid)}})

    push("S", "搜索图")
    prod = item["product"]
    push("M", f"商品主图｜标题：{prod['title']}")
    for i in range(1, min(len(prod.get("carousel_images", [])), 4) + 1):
        push(f"V{i}", f"轮播图 {i}")
    tail = "bbox：" + json.dumps(item.get("bbox"))
    if prod.get("skus"):
        tail += "\n【SKU 信息】" + json.dumps(prod["skus"], ensure_ascii=False)
    tail += ("\n\n请按输出 Schema 输出一个 JSON 对象，必须包含全部顶层字段：label, abstain_reason, spec_version, "
             "subject, subject_judgement, category_rule_hit, rule_refs, attribute_checklist, conflicts, "
             "unverified, sku_match, rationale。属性比对过程写入 attribute_checklist，不要写进 rationale。")
    content.append({"type": "text", "text": tail})
    return content


# ---------- API（流式） ----------
# 请求一律带 stream=True，按 SSE 收增量：文本边到边打印，tool_calls 的 arguments 往往被切成
# 多个分片，必须按 index 累积、拼完再解析。收完仍然还原成普通 response 的 dict 形状，
# 所以 run_one / sft_translate 那边的代码一行不用改。

STREAM = True        # 是否流式；--no-stream 时置 False，回落到一次性 JSON
STREAM_USAGE = True  # 是否要结尾的 usage 分片（OpenAI / 百炼 / vLLM 都支持；报 400 会自动关掉）


def build_payload(model, messages, tools, stream):
    payload = {"model": model, "messages": messages, "temperature": 0, "max_tokens": 4096}
    if IS_DASHSCOPE:  # 百炼私有参数，第三方端点不认
        payload["enable_thinking"] = False
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    elif JSON_MODE:
        payload["response_format"] = {"type": "json_object"}
    if stream:
        payload["stream"] = True
        if STREAM_USAGE:
            payload["stream_options"] = {"include_usage": True}
    return payload


def iter_sse_payloads(resp):
    """把 SSE 响应体拆成一个个 chunk dict（跳过心跳、半包和非 JSON 行）。"""
    for raw in resp:
        line = raw.decode("utf-8", "replace").strip()
        if not line or line.startswith(":"):  # 空行 / 心跳注释
            continue
        if line.startswith("data:"):
            line = line[5:].strip()
        if line == "[DONE]":
            break
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue  # 半包或非 JSON 心跳，跳过


def assemble_chunks(chunks, on_text=None):
    """把 chunk 序列拼回 {"choices":[{"message": {...}}], "usage": {...}}。
    urllib 版和 openai SDK 版共用这一段，保证两版结果一致。"""
    content, calls, usage, finish = [], {}, None, None
    for chunk in chunks:
        if chunk.get("usage"):
            usage = chunk["usage"]
        for ch in chunk.get("choices") or []:
            if ch.get("finish_reason"):
                finish = ch["finish_reason"]
            delta = ch.get("delta") or {}
            piece = delta.get("content") or ""
            if piece:
                content.append(piece)
                if on_text:
                    on_text(piece)
            for tc in delta.get("tool_calls") or []:
                slot = calls.setdefault(tc.get("index", 0), {"id": None, "name": "", "arguments": ""})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name") and fn["name"] not in slot["name"]:  # 名字一般只发一次，避免重复拼接
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["arguments"] += fn["arguments"]  # 参数必是分片，逐段累积
    message = {"role": "assistant", "content": "".join(content) or None}
    if calls:
        message["tool_calls"] = [{"id": v["id"] or f"call_{i}", "type": "function",
                                  "function": {"name": v["name"], "arguments": v["arguments"] or "{}"}}
                                 for i, v in sorted(calls.items())]
    return {"choices": [{"index": 0, "message": message, "finish_reason": finish}], "usage": usage}


def consume_stream(resp, on_text=None):
    """urllib 响应 → 拼好的 response dict。"""
    return assemble_chunks(iter_sse_payloads(resp), on_text)


def call_api(key, model, messages, tools=None, stream=None, on_text=None):
    """stream=None 时跟随模块级 STREAM。on_text 用来把文本增量实时打出去（只影响显示，不影响结果）。
    stream_options 被服务端拒掉的那次重试不占重试次数。"""
    global STREAM_USAGE
    use_stream = STREAM if stream is None else stream
    attempt = 0
    while attempt < 3:
        payload = build_payload(model, messages, tools, use_stream)
        req = urllib.request.Request(API, data=json.dumps(payload).encode(),
                                     headers={"Authorization": f"Bearer {key}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                if not use_stream:
                    return json.load(r)
                return consume_stream(r, on_text)
        except urllib.error.HTTPError as e:
            body = e.read().decode()[:500]
            # 有的服务端不认 stream_options，去掉后原样再发一次
            if use_stream and STREAM_USAGE and "stream_options" in body:
                STREAM_USAGE = False
                continue
            attempt += 1
            if e.code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(3 * attempt)
                continue
            raise RuntimeError(f"HTTP {e.code}: {body}")
        except urllib.error.URLError as e:
            attempt += 1
            if attempt < 3:
                time.sleep(3 * attempt)
                continue
            raise RuntimeError(f"连接 {API} 失败：{e.reason}")
    raise RuntimeError("请求重试 3 次仍失败")


def extract_json(text):
    if not text:
        return None
    t = text.strip()
    s, e = t.find("{"), t.rfind("}")
    if s == -1 or e == -1:
        return None
    try:
        return json.loads(t[s:e + 1])
    except json.JSONDecodeError:
        return None


# ---------- 主循环 ----------

def run_one(item, base_dir, key, model, system_prompt, tool_names, max_tool_rounds, max_calls,
            stream=None, echo=False):
    """tool_names 为空 = 不挂工具。max_tool_rounds = 允许带 tool_calls 的 assistant 轮数；
    最后一轮不挂工具，模型必须直接给结论。echo=True 时把流式文本实时打到 stderr。"""
    book = ImageBook(base_dir, item["pair_id"])
    messages = [{"role": "system", "content": system_prompt},
                {"role": "user", "content": build_user_content(item, base_dir, book)}]
    trace = {"pair_id": item["pair_id"], "turns": [], "parsed": None,
             "images_sent": len(book.paths),
             "config": {"tools": tool_names, "max_tool_rounds": max_tool_rounds}}
    t0 = time.time()
    n_calls = 0
    parsed = None

    def on_text(piece):
        sys.stderr.write(piece)
        sys.stderr.flush()

    for turn in range(max_tool_rounds + 1):
        tools = tool_specs(tool_names) if (tool_names and turn < max_tool_rounds and n_calls < max_calls) else None
        resp = call_api(key, model, messages, tools, stream=stream, on_text=on_text if echo else None)
        if echo:
            sys.stderr.write("\n")
        msg = resp["choices"][0]["message"]
        messages.append({"role": "assistant",
                         "content": msg.get("content"),
                         **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {})})
        trace["turns"].append({"turn": turn, "content": msg.get("content"),
                               "tools": [tc["function"]["name"] for tc in (msg.get("tool_calls") or [])],
                               "usage": resp.get("usage")})

        if not msg.get("tool_calls"):
            parsed = extract_json(msg.get("content"))
            break

        for tc in msg["tool_calls"]:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            t1 = time.time()
            text, new_id = run_tool(tc["function"]["name"], args, book)
            n_calls += 1
            trace["turns"][-1].setdefault("tool_results", []).append(
                {"name": tc["function"]["name"], "args": args, "ok": not text.startswith("失败"),
                 "new_image": new_id, "latency_s": round(time.time() - t1, 2)})
            append_tool_result(messages, book, tc["id"], text, new_id)

    # 轮数用完仍没拿到合法 JSON：不带工具再要一次
    if parsed is None:
        messages.append({"role": "user", "content": "工具轮数已用完。请基于已有证据直接输出最终 JSON。"})
        resp = call_api(key, model, messages, None, stream=stream, on_text=on_text if echo else None)
        if echo:
            sys.stderr.write("\n")
        msg = resp["choices"][0]["message"]
        trace["turns"].append({"turn": "final", "content": msg.get("content"),
                               "tools": [], "usage": resp.get("usage")})
        parsed = extract_json(msg.get("content"))

    trace["parsed"] = parsed
    trace["label"] = (parsed or {}).get("label")
    trace["tool_calls"] = n_calls
    trace["images_sent"] = len(book.paths)
    trace["latency_s"] = round(time.time() - t0, 1)
    return trace


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("subset", help="data/ 下的测试集目录名，如 eval_v0")
    ap.add_argument("--model", default="qwen3.5-35b-a3b")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--tools", default=",".join(DEFAULT_TOOLS),
                    help="逗号分隔的工具名；可选：" + ",".join(TOOL_REGISTRY))
    ap.add_argument("--max-tool-rounds", type=int, default=DEFAULT_MAX_TOOL_ROUNDS,
                    help="单个样本最多几轮工具调用")
    ap.add_argument("--max-calls", type=int, default=8, help="单个样本最多几次工具调用（安全上限）")
    ap.add_argument("--no-tools", action="store_true", help="消融基线：不挂任何工具")
    ap.add_argument("--out-tag", default="")
    ap.add_argument("--no-stream", action="store_true",
                    help="关掉流式，改回一次性 JSON（排查服务端 SSE 兼容问题时用）")
    ap.add_argument("--show-stream", action="store_true",
                    help="把流式增量文本实时打到 stderr，看得见模型在写什么")
    ap.add_argument("--pretty", action="store_true",
                    help="额外输出同名 .json（带缩进的 JSON 数组，内嵌 JSON 已展开），只供阅读")
    args = ap.parse_args()

    stream = not args.no_stream
    key = get_api_key()

    try:
        tool_names = [] if args.no_tools else parse_tool_names(args.tools)
    except ValueError as e:
        sys.exit(str(e))

    base_dir = os.path.join(DATA, args.subset)
    items = [json.loads(l) for l in open(os.path.join(base_dir, "agent_inputs.jsonl"), encoding="utf-8")]
    if args.limit:
        items = items[: args.limit]

    tag = args.out_tag or ("notools" if not tool_names else "loop-" + "+".join(tool_names) + f"-r{args.max_tool_rounds}")
    out_path = os.path.join(base_dir, f"traces_{args.model}_{tag}.jsonl")

    records = read_records(out_path)
    done = {r["pair_id"] for r in records if r.get("parsed")}  # 只有真拿到结果的才算完成，失败的重跑
    pretty_path = dump_pretty(out_path, records) if args.pretty else None

    system_prompt = load_system_prompt() + tool_guide(tool_names, args.max_tool_rounds)
    n_ok = n_bad = 0
    with open(out_path, "a", encoding="utf-8") as fout:
        for idx, item in enumerate(items, 1):
            if item["pair_id"] in done:
                continue
            tag_s = f"[{idx}/{len(items)}] {item['pair_id']}"
            try:
                tr = run_one(item, base_dir, key, args.model, system_prompt,
                             tool_names, args.max_tool_rounds, args.max_calls,
                             stream=stream, echo=args.show_stream)
            except Exception as e:
                print(f"{tag_s} 失败：{e}")
                tr = {"pair_id": item["pair_id"], "error": str(e)}
            records.append(tr)
            fout.write(json.dumps(tr, ensure_ascii=False) + "\n")
            fout.flush()
            if args.pretty:
                dump_pretty(out_path, records)
            if tr.get("parsed") is None:
                n_bad += 1
                print(f"{tag_s} 未拿到合法 JSON：" + (tr["error"] if tr.get("error") else
                      f"工具 {tr.get('tool_calls')} 次，{tr.get('latency_s')}s"))
            else:
                n_ok += 1
                print(f"{tag_s} label={tr['label']} 工具 {tr['tool_calls']} 次 "
                      f"图 {tr['images_sent']} 张 {tr['latency_s']}s")
    print(f"\n完成：合法 {n_ok}，失败 {n_bad} → {out_path}")
    if pretty_path:
        print(f"便于阅读的版本 → {pretty_path}")


if __name__ == "__main__":
    main()