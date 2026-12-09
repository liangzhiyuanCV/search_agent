#!/usr/bin/env python3
"""基于 openai 官方 SDK 的 agent loop：多轮工具调用 + trace 落盘。

用法（必须用 python3.13，它带 Pillow）：
    export LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
    export LLM_API_KEY=sk-xxx
    python3.13 scripts/agent_loop_sdk.py eval_demo --limit 3                  # 默认只装 crop_zoom，最多 3 轮
    python3.13 scripts/agent_loop_sdk.py eval_demo --workers 4                # 4 条并发
    python3.13 scripts/agent_loop_sdk.py eval_demo --no-tools --pretty        # 消融基线 + 带缩进的 .json

和 agent_loop.py（urllib 手写请求）的区别：
- 请求走 openai.OpenAI(base_url=...)，超时、重试、错误类型都由 SDK 管，不用自己写退避
- --workers 并发跑多个 pair；每个 pair 有独立 ImageBook，互不干扰
- 工具、提示词、消息排列全部复用 agent_loop.py，轨迹字段与它逐字一致，可直接对比
输出：data/<subset>/traces_<model>_<tag>-sdk.jsonl（带 -sdk 后缀，不会覆盖 urllib 版结果）
"""
import argparse, json, os, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from openai import OpenAI, OpenAIError
from agent_loop import (DATA, DEFAULT_MAX_TOOL_ROUNDS, DEFAULT_TOOLS, ImageBook, append_tool_result,
                        assemble_chunks, build_user_content, dump_pretty, extract_json, load_system_prompt,
                        parse_tool_names, read_records, run_tool, tool_specs, tool_guide)
from run_eval import BASE_URL, IS_DASHSCOPE, JSON_MODE, get_api_key


def make_client():
    """SDK 自己管超时和重试；base_url 来自 LLM_BASE_URL。"""
    return OpenAI(base_url=BASE_URL, api_key=get_api_key(), timeout=180, max_retries=3)


def chat_once(client, model, messages, tools=None, stream=True, on_text=None):
    kwargs = {"model": model, "messages": messages, "temperature": 0, "max_tokens": 4096}
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"
    elif JSON_MODE:
        kwargs["response_format"] = {"type": "json_object"}
    if IS_DASHSCOPE:  # 百炼私有参数，走 extra_body 透传
        kwargs["extra_body"] = {"enable_thinking": False}
    if not stream:
        try:
            # 统一转成 dict，下游只认这一种形状（流式那条路也是 dict）
            return client.chat.completions.create(**kwargs).model_dump()
        except OpenAIError as e:
            raise RuntimeError(f"{type(e).__name__}: {e}") from e
    kwargs["stream"] = True
    kwargs["stream_options"] = {"include_usage": True}
    try:
        return assemble_chunks((c.model_dump() for c in client.chat.completions.create(**kwargs)), on_text)
    except OpenAIError as e:
        if "stream_options" in str(e):  # 个别端点不认，去掉再来一次
            kwargs.pop("stream_options")
            try:
                return assemble_chunks((c.model_dump() for c in client.chat.completions.create(**kwargs)), on_text)
            except OpenAIError as e2:
                raise RuntimeError(f"{type(e2).__name__}: {e2}") from e2
        raise RuntimeError(f"{type(e).__name__}: {e}") from e


def run_one(client, item, base_dir, model, system_prompt, tool_names, max_tool_rounds, max_calls,
            stream=True, echo=False):
    """与 agent_loop.run_one 同一套流程：工具轮数用完仍没拿到 JSON，就再要一次纯文本。
    消息一律用 dict 表示（和 agent_loop / SFT 数据同构），SDK 的 chunk 已在 chat_once 里转好。"""
    book = ImageBook(base_dir, item["pair_id"])
    messages = [{"role": "system", "content": system_prompt},
                {"role": "user", "content": build_user_content(item, base_dir, book)}]
    trace = {"pair_id": item["pair_id"], "turns": [], "parsed": None,
             "images_sent": len(book.paths),
             "config": {"tools": tool_names, "max_tool_rounds": max_tool_rounds, "sdk": True}}
    t0 = time.time()
    n_calls = 0
    parsed = None

    def on_text(piece):
        sys.stderr.write(piece)
        sys.stderr.flush()

    def ask(msgs, tools):
        return chat_once(client, model, msgs, tools, stream=stream, on_text=on_text if echo else None)

    for turn in range(max_tool_rounds + 1):
        tools = tool_specs(tool_names) if (tool_names and turn < max_tool_rounds and n_calls < max_calls) else None
        resp = ask(messages, tools)
        if echo:
            sys.stderr.write("\n")
        msg = resp["choices"][0]["message"]
        messages.append({"role": "assistant", "content": msg.get("content"),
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

    if parsed is None:
        messages.append({"role": "user", "content": "工具轮数已用完。请基于已有证据直接输出最终 JSON。"})
        resp = ask(messages, None)
        if echo:
            sys.stderr.write("\n")
        msg = resp["choices"][0]["message"]
        trace["turns"].append({"turn": "final", "content": msg.get("content"), "tools": [], "usage": resp.get("usage")})
        parsed = extract_json(msg.get("content"))

    trace["parsed"] = parsed
    trace["label"] = (parsed or {}).get("label")
    trace["tool_calls"] = n_calls
    trace["images_sent"] = len(book.paths)
    trace["latency_s"] = round(time.time() - t0, 1)
    return trace


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("subset", help="data/ 下的测试集目录名，如 eval_demo")
    ap.add_argument("--model", default="qwen3.5-35b-a3b")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--tools", default=",".join(DEFAULT_TOOLS),
                    help="逗号分隔的工具名；可选：crop_zoom,compose_compare,lookup_category_rules")
    ap.add_argument("--max-tool-rounds", type=int, default=DEFAULT_MAX_TOOL_ROUNDS)
    ap.add_argument("--max-calls", type=int, default=8, help="单个样本最多几次工具调用（安全上限）")
    ap.add_argument("--no-tools", action="store_true", help="消融基线：不挂任何工具")
    ap.add_argument("--workers", type=int, default=1, help="并发跑几个 pair，默认 1；接口限流时调小")
    ap.add_argument("--out-tag", default="")
    ap.add_argument("--no-stream", action="store_true",
                    help="关掉流式，改回一次性 JSON（排查服务端 SSE 兼容问题时用）")
    ap.add_argument("--show-stream", action="store_true",
                    help="把流式增量文本实时打到 stderr；并发时多个 pair 会交织，建议配 --workers 1")
    ap.add_argument("--pretty", action="store_true",
                    help="额外输出同名 .json（带缩进的 JSON 数组，内嵌 JSON 已展开），只供阅读")
    args = ap.parse_args()

    stream = not args.no_stream

    try:
        tool_names = [] if args.no_tools else parse_tool_names(args.tools)
    except ValueError as e:
        sys.exit(str(e))

    base_dir = os.path.join(DATA, args.subset)
    items = [json.loads(l) for l in open(os.path.join(base_dir, "agent_inputs.jsonl"), encoding="utf-8")]
    if args.limit:
        items = items[: args.limit]

    base_tag = args.out_tag or ("notools" if not tool_names else
                                "loop-" + "+".join(tool_names) + f"-r{args.max_tool_rounds}")
    out_path = os.path.join(base_dir, f"traces_{args.model}_{base_tag}-sdk.jsonl")

    records = read_records(out_path)
    done = {r["pair_id"] for r in records if r.get("parsed")}  # 只有真拿到结果的才算完成
    pretty_path = dump_pretty(out_path, records) if args.pretty else None
    todo = [it for it in items if it["pair_id"] not in done]

    system_prompt = load_system_prompt() + tool_guide(tool_names, args.max_tool_rounds)
    client = make_client()
    n_ok = n_bad = 0
    total = len(todo)
    print(f"待跑 {total} 条（已跳过 {len(items) - total} 条），并发 {args.workers} → {out_path}")

    with open(out_path, "a", encoding="utf-8") as fout, ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(run_one, client, it, base_dir, args.model, system_prompt,
                               tool_names, args.max_tool_rounds, args.max_calls,
                               stream, args.show_stream): it for it in todo}
        for i, fut in enumerate(as_completed(futures), 1):
            item = futures[fut]
            tag_s = f"[{i}/{total}] {item['pair_id']}"
            try:
                tr = fut.result()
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