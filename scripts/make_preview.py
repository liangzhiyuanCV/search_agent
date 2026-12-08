#!/usr/bin/env python3
"""把 data/samples/abo_pairs.csv 内嵌到单文件 HTML 预览页（data/samples/样本预览.html）。
页面功能：按类别筛选、逐组勾选、全选/反选、导出子集 CSV。"""
import csv, json, os

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(SCRIPTS, "..", "data")
rows = list(csv.DictReader(open(os.path.join(DATA_DIR, "samples", "abo_pairs.csv"), encoding="utf-8")))
# 清单里的路径相对 data/，预览页位于 data/samples/，需加 ../ 前缀
for r in rows:
    r["search_image"] = "../" + r["search_image"].replace("\\", "/")
    r["product_main_image"] = "../" + r["product_main_image"].replace("\\", "/")
    r["product_other_images"] = ";".join(
        "../" + p for p in r["product_other_images"].split(";") if p)
data_json = json.dumps(rows, ensure_ascii=False)

REL_LABEL = {"same_listing": "同商品多图（候选 2）", "same_type": "同品类不同品牌（候选 0/1）", "cross_type": "跨品类（候选 0）"}

page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>电商图搜样本预览 · 子集勾选</title>
<link rel="stylesheet" href="https://miaoda.feishu.cn/fonts/css2?family=Noto+Sans+SC:wght@400;500;700&display=swap">
<style>
:root {{ --bg:#f5f6f8; --card:#fff; --line:#e5e7eb; --text:#1f2328; --muted:#6b7280; --accent:#2f6fed; --accent-soft:#e8f0fe; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font-family:"Noto Sans SC","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--text); }}
header {{ position:sticky; top:0; z-index:10; background:var(--card); border-bottom:1px solid var(--line); padding:14px 24px; display:flex; align-items:center; gap:18px; flex-wrap:wrap; }}
h1 {{ font-size:17px; margin:0; font-weight:700; }}
.stat {{ font-size:13px; color:var(--muted); }}
.stat b {{ color:var(--accent); font-size:16px; }}
.filters {{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; }}
.chip {{ border:1px solid var(--line); background:#fff; border-radius:999px; padding:5px 12px; font-size:13px; cursor:pointer; color:var(--text); }}
.chip.active {{ background:var(--accent-soft); border-color:var(--accent); color:var(--accent); font-weight:500; }}
.spacer {{ flex:1; }}
button {{ font-family:inherit; font-size:13px; border-radius:8px; padding:7px 14px; cursor:pointer; border:1px solid var(--line); background:#fff; }}
button.primary {{ background:var(--accent); color:#fff; border-color:var(--accent); font-weight:500; }}
button:disabled {{ opacity:.5; cursor:not-allowed; }}
main {{ padding:18px 24px; display:grid; grid-template-columns:repeat(auto-fill,minmax(460px,1fr)); gap:16px; }}
.card {{ background:var(--card); border:2px solid var(--line); border-radius:12px; overflow:hidden; transition:border-color .15s; display:flex; flex-direction:column; }}
.card.selected {{ border-color:var(--accent); }}
.card-top {{ display:flex; align-items:center; gap:10px; padding:10px 12px; border-bottom:1px solid var(--line); font-size:12px; color:var(--muted); }}
.card-top input[type=checkbox] {{ width:16px; height:16px; accent-color:var(--accent); cursor:pointer; }}
.card-top .pid {{ font-weight:500; color:var(--text); }}
.tag {{ padding:2px 8px; border-radius:6px; background:#f1f3f5; font-size:11px; }}
.tag.l2 {{ background:#e6f4ea; color:#1e7f3c; }} .tag.l01 {{ background:#fff4e0; color:#9a5b00; }} .tag.l0 {{ background:#fde8e8; color:#b42318; }}
.imgs {{ display:grid; grid-template-columns:1fr 1fr; gap:1px; background:var(--line); }}
.imgs figure {{ margin:0; background:#fafafa; aspect-ratio:1; display:flex; align-items:center; justify-content:center; overflow:hidden; position:relative; }}
.imgs img {{ max-width:100%; max-height:100%; object-fit:contain; }}
.imgs figcaption {{ position:absolute; left:8px; top:6px; font-size:11px; background:rgba(0,0,0,.5); color:#fff; padding:2px 6px; border-radius:4px; }}
.meta {{ padding:10px 12px 12px; font-size:12px; color:var(--muted); line-height:1.6; }}
.meta .title {{ color:var(--text); font-size:13px; margin-bottom:4px; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }}
.kv span {{ margin-right:12px; }}
.empty {{ grid-column:1/-1; text-align:center; color:var(--muted); padding:60px; }}
footer {{ position:sticky; bottom:0; background:var(--card); border-top:1px solid var(--line); padding:10px 24px; display:flex; align-items:center; gap:12px; font-size:13px; }}
footer input {{ padding:6px 10px; border:1px solid var(--line); border-radius:8px; width:240px; font-family:inherit; }}
</style>
</head>
<body>
<header>
  <h1>电商图搜样本预览</h1>
  <span class="stat">共 <b id="total">{len(rows)}</b> 组 · 已选 <b id="selCount">0</b></span>
  <div class="filters" id="filters">
    <button class="chip active" data-rel="all">全部</button>
    <button class="chip" data-rel="same_listing">同商品多图 · 300</button>
    <button class="chip" data-rel="same_type">同品类不同品牌 · 275</button>
    <button class="chip" data-rel="cross_type">跨品类 · 80</button>
  </div>
  <div class="spacer"></div>
  <button id="selectAll">全选当前筛选</button>
  <button id="invert">反选当前筛选</button>
  <button id="clear">清空</button>
</header>
<main id="grid"></main>
<footer>
  <input id="subsetName" placeholder="子集名称，如 eval_v0" value="eval_v0">
  <button class="primary" id="export">导出勾选的子集（CSV）</button>
  <span class="stat" id="hint">导出后运行 <code>python3 scripts/materialize_subset.py &lt;csv&gt;</code> 可把图片复制到独立文件夹</span>
</footer>
<script>
const PAIRS = {data_json};
const REL = {json.dumps(REL_LABEL, ensure_ascii=False)};
let filter = "all";
const selected = new Set(JSON.parse(localStorage.getItem("pairSel") || "[]"));

const grid = document.getElementById("grid");
function tagClass(hint) {{ return hint === "2" ? "l2" : hint === "0" ? "l0" : "l01"; }}

function render() {{
  const list = PAIRS.filter(p => filter === "all" || p.relation === filter);
  grid.innerHTML = "";
  if (!list.length) {{ grid.innerHTML = '<div class="empty">没有匹配的样本</div>'; return; }}
  for (const p of list) {{
    const card = document.createElement("div");
    card.className = "card" + (selected.has(p.pair_id) ? " selected" : "");
    card.dataset.id = p.pair_id;
    const others = p.product_other_images ? `<span>+${{p.product_other_images.split(";").length}} 张轮播图</span>` : "";
    card.innerHTML = `
      <div class="card-top">
        <input type="checkbox" ${{selected.has(p.pair_id) ? "checked" : ""}}>
        <span class="pid">${{p.pair_id}}</span>
        <span class="tag ${{tagClass(p.label_hint)}}">${{REL[p.relation]}}</span>
        <span class="tag">${{p.product_type || "-"}}</span>
      </div>
      <div class="imgs">
        <figure><img loading="lazy" src="${{p.search_image}}" alt=""><figcaption>搜索图</figcaption></figure>
        <figure><img loading="lazy" src="${{p.product_main_image}}" alt=""><figcaption>商品主图</figcaption></figure>
      </div>
      <div class="meta">
        <div class="title">${{p.product_title || "(无标题)"}}</div>
        <div class="kv"><span>品牌：${{p.product_brand || "-"}}</span><span>颜色：${{p.product_color || "-"}}</span><span>型号：${{p.product_model || "-"}}</span>${{others}}</div>
      </div>`;
    card.querySelector("input").addEventListener("change", e => {{
      if (e.target.checked) selected.add(p.pair_id); else selected.delete(p.pair_id);
      card.classList.toggle("selected", e.target.checked);
      updateCount(); save();
    }});
    card.querySelector(".card-top").addEventListener("click", e => {{
      if (e.target.tagName === "INPUT") return;
      const cb = card.querySelector("input"); cb.checked = !cb.checked; cb.dispatchEvent(new Event("change"));
    }});
    grid.appendChild(card);
  }}
}}
function updateCount() {{ document.getElementById("selCount").textContent = selected.size; }}
function save() {{ localStorage.setItem("pairSel", JSON.stringify([...selected])); }}

document.getElementById("filters").addEventListener("click", e => {{
  const b = e.target.closest(".chip"); if (!b) return;
  filter = b.dataset.rel;
  document.querySelectorAll(".chip").forEach(c => c.classList.toggle("active", c === b));
  render();
}});
document.getElementById("selectAll").onclick = () => {{
  PAIRS.filter(p => filter === "all" || p.relation === filter).forEach(p => selected.add(p.pair_id));
  updateCount(); save(); render();
}};
document.getElementById("invert").onclick = () => {{
  PAIRS.filter(p => filter === "all" || p.relation === filter).forEach(p => selected.has(p.pair_id) ? selected.delete(p.pair_id) : selected.add(p.pair_id));
  updateCount(); save(); render();
}};
document.getElementById("clear").onclick = () => {{ selected.clear(); updateCount(); save(); render(); }};

document.getElementById("export").onclick = () => {{
  const name = document.getElementById("subsetName").value.trim() || "subset";
  const rows = PAIRS.filter(p => selected.has(p.pair_id));
  if (!rows.length) {{ alert("请先勾选样本"); return; }}
  const fields = Object.keys(PAIRS[0]);
  const esc = v => `"${{String(v ?? "").replace(/"/g, '""')}}"`;
  const csv = [fields.join(","), ...rows.map(r => fields.map(f => esc(r[f])).join(","))].join("\\n");
  const blob = new Blob(["\\ufeff" + csv], {{ type: "text/csv;charset=utf-8" }});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `subset_${{name}}.csv`;
  a.click();
  document.getElementById("hint").textContent = `已导出 ${{rows.length}} 组 → subset_${{name}}.csv（在浏览器下载目录）`;
}};
render(); updateCount();
</script>
</body>
</html>
"""
out = os.path.join(DATA_DIR, "samples", "样本预览.html")
open(out, "w", encoding="utf-8").write(page)
print("written", out, len(page) // 1024, "KB")
