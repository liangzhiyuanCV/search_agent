# 电商图搜 Agent 数据集调研报告

调研时间：2026-12-03
对应任务：给定用户搜索图 + 候选商品（主图、标题、轮播图、SKU 图文），输出 0 / 1 / 2 / -1 标签及属性级依据（见《电商图搜Agent判定规范》v1.0）

---

## 1. 结论摘要

1. **没有现成数据集直接匹配本任务的标注体系。** 现有数据分三类：同款二值匹配（Shopee）、SKU 级商品分类（Products-10K、AliProducts）、商品图文库（MEP-3M、M5Product、ABO）。没有一个提供“同主体 + 属性是否完全一致”的三档标签，更没有属性级判断依据。
2. **标签 0 和 2 可以从现有数据低成本构造，标签 1 是最大缺口。** 同 SKU 的不同来源图可近似为 2，不同类目近似为 0；“同主体但属性有差异”的配对几乎无现成标注，需要基于 SPU–SKU 关系或属性表构造后人工确认。
3. **推荐组合**：Products-10K（京东，人工标注，含商家图 + 用户实拍图，国内可下载）作为搜索图 vs 商品图的底座；Shopee Product Matching 补充同款分组与标题；MEP-3M / M5Product 提供中文商品图文与属性结构，用于类目规则建设；服装类目可用 DeepFashion2 补充 consumer–shop 跨域对。
4. **多图轮播 + SKU 图文的结构性数据没有任何公开数据集提供**，这部分只能来自业务方或自建采集。
5. **许可风险**：主流数据集多为 CC BY-NC（非商用），仅 ABO 为 CC BY 4.0。用于内部研究、评测和方法验证可行，商用训练前需法务确认。

---

## 2. 数据集清单

### 2.1 同款 / 实体匹配类（直接相关）

| 数据集 | 来源 | 规模 | 内容 | 与本任务匹配度 | 获取 / 许可 |
|---|---|---|---|---|---|
| Shopee Product Matching | Shopee / Kaggle 2021 | 34,250 条商品帖，32,412 张图 | 每条含标题、图片、phash；`label_group` 标识同一商品的不同帖子 | **中**。提供“同款”分组，可构造 0/2；但同款定义较粗，无属性差异标注，无 SKU 结构 | Kaggle 竞赛数据 |
| Products-10K | 京东 | 约 1 万 SKU，15–19 万张图 | SKU 级人工标注，含商家展示图与用户实拍图，类目层级树 | **高**。SKU 级标签 + 跨域双源图，最接近“搜索图 vs 商品图”；缺标题、SKU 属性、轮播图 | OneDrive / JD 盘，需同意使用条款 |
| Retail-786k | 欧洲零售传单 | 78.6 万张图，1.88 万商品，3,298 个实体 | 商品图 + 实体标注（实体 = 可比价商品的等价类） | **中**。“实体”概念接近“同主体”，可用于 0 vs 非 0 的主体判定研究；场景为传单扫描图，无用户搜索图 | Zenodo，开放下载 |
| DeepFashion2 | CUHK | 49.1 万张图，873K consumer–shop 对，4.38 万服装身份 | 服装图，含 bbox、关键点、属性，用户拍摄图与商业图配对 | **服装类目高**。跨域同款对 + bbox，适合服装类目规则与评测；不覆盖其他类目 | 官网 / Hugging Face，非商用 |
| Street2Shop | UNC | 40.4 万商家图，2 万街拍图，3.9 万匹配对 | 街拍图与商家图的精确同款对 | **服装类目中**。规模较小，可作补充 | 官网 |

### 2.2 SKU 级分类 / 细粒度识别类（间接相关）

| 数据集 | 来源 | 规模 | 内容 | 与本任务匹配度 | 获取 / 许可 |
|---|---|---|---|---|---|
| AliProducts | 阿里 / 天池 | 250 万训练图（噪声标签）+ 14.8 万验证图 + 25 万测试图，5 万 SKU 级类目 | 商品图 + SKU 级类目标签，覆盖食品、美妆、服饰等 | **中**。SKU 级细粒度类目可用于训练主体识别与类目分类；是分类任务而非配对，训练集噪声大 | 天池竞赛页面 |
| Product1M | 阿里 | 118 万图文对 | 化妆品实例级图文对，弱监督 | **低–中**。仅化妆品，实例级弱监督 | 论文附带 |
| RP2K | 品览数据 | 50 万+ 图，2,000 类 | 零售货架实拍图，含尺寸 / 形状 / 口味标注 | **低**。货架场景，与搜索图场景差异大 | 官网申请 |

### 2.3 商品图文库类（用于类目规则、属性知识、预训练）

| 数据集 | 来源 | 规模 | 内容 | 与本任务匹配度 | 获取 / 许可 |
|---|---|---|---|---|---|
| MEP-3M | 南京理工 / IJCAI Workshop | 300 万+ 商品，599 个细分类目 | 图片 + 中文标题 + OCR 文本 + 层级标签，人工抽检 | **中**。中文电商图文，适合类目规则建设、属性词挖掘与类目识别训练 | GitHub，非商用 |
| M5Product | 阿里 / 中科大 | 631 万商品，6,000+ 类目，5,000+ 属性 | 图、文、属性表、视频、音频五模态；每商品至少 5 图，但公开版仅主图 | **中**。属性表可用于构造“同主体不同属性”候选对 | CC BY-NC-SA 4.0 |
| MUGE（牧歌） | 阿里达摩院 / 天池 | 大规模中文图文对 | 中文电商图文检索基准 | **低–中**。图文检索，可用于中文商品表示预训练 | CC BY-NC 4.0，天池 / ModelScope |
| Real20M | 北大 | 2,000 万+ 商品与短视频 | 商品图、视频、文本，query 驱动组织 | **低**。跨域检索，与本任务距离较远 | GitHub |
| Amazon Berkeley Objects (ABO) | Amazon | 147,702 个商品，398,212 张图 | 多语言标题、品牌、型号、材质等元数据 + 商品图 + 3D 模型 | **低–中**。结构化属性 + 多图，可做属性对齐实验；无用户搜索图 | **CC BY 4.0**（可商用） |
| Amazon Reviews'23 | UCSD McAuley Lab | 3,300 万+ 商品元数据 | 标题、描述、价格、部分商品图 | **低**。规模大但图像覆盖不全，无配对标注 | Hugging Face |
| WDC Products / LSPM | Web Data Commons | 2,600 万 offer，1,600 万同款簇；4,400 人工验证对 | 文本 offer，基于 GTIN/MPN 聚类 | **低**。文本为主、图片少；可作为“同款”文本定义的参考 | 官网，开放下载 |

---

## 3. 与本任务标签体系的差距分析

| 标签 | 现有数据可否构造 | 构造方式 | 缺口 |
|---|---|---|---|
| 0 不同商品 | **容易** | 不同类目 / 不同 SKU 随机配对（本任务采用随机配对，天然满足） | 需注意“同类目不同 SKU”应判 1 而非 0，构造时要区分类目层级 |
| 2 同主体且属性全同 | **较容易** | 同 SKU 的不同来源图：Products-10K（商家图 vs 用户图）、DeepFashion2（consumer–shop 对）、Shopee 同 label_group | 现有数据不保证“属性完全一致”（例如同 label_group 内可能混有不同配色），需抽检 |
| 1 同主体但属性不同 | **困难，最大缺口** | 基于 SPU–SKU 关系（同 SPU 不同 SKU）或 M5Product 属性表生成候选对，再人工确认属性差异 | 无现成标注；Products-10K 的 SKU 层级树可近似（同父节点不同 SKU），但父节点是否等于“同主体”需人工核验 |
| -1 无法决策 | **需人工构造** | 对现有图做模糊、遮挡、裁空等扰动 | 白名单条件（G7-a/b/c）可控生成，成本低 |
| 属性级判断依据 | **无** | 需按规范 v1.0 人工标注 | M5Product 属性表、ABO 元数据可辅助标注，但不覆盖视觉细节属性 |
| 输入结构（轮播图 × M、SKU 图文 × N） | **无** | 业务方数据或自建采集 | 公开数据集几乎不提供 SKU 图与 SKU 文本的对应关系 |

---

## 4. 建议的数据获取路线

**阶段一：公开数据搭评测集 v0（约 1 周）**
- 下载 Products-10K、Shopee Product Matching、MEP-3M 子集。
- 从 Products-10K 构造：同 SKU 商家图–用户图对 → 候选 2；不同顶层类目对 → 0。
- 从 Shopee 构造：同 label_group 对 → 候选 2；不同 group 对 → 0。
- 人工抽检各 100–200 对，剔除混色 / 混规格的伪 2，按规范 v1.0 补属性依据标注。
- 目标：形成 500–1,000 对、以 0/2 为主的评测集，用于验证 Agent 流程与弃权率。

**阶段二：补标签 1 与真实输入结构（2–4 周）**
- 从业务方获取真实搜索图 + 商品轮播图 + SKU 图文样本（这是唯一能覆盖完整输入结构的渠道）。
- 利用 SPU–SKU 关系或属性表筛选“同主体不同属性”候选，人工按规范标注 300–500 对，重点覆盖高频类目。
- 合成 -1 样本（模糊、遮挡、空 bbox）各 30–50 例。

**阶段三：badcase 回流**
- 试跑产出的 1→2、2→1 错误经评审后进入规范案例库；miss 日志中的类目优先补类目规则。

---

## 5. 风险与注意事项

1. **许可**：Products-10K、MEP-3M、M5Product、MUGE、DeepFashion2 均为非商用或需申请条款；Shopee 竞赛数据受 Kaggle 规则约束。内部研究与评测可用，商用前需法务确认。ABO 是少数可商用的选择。
2. **爬取合规**：直接爬取电商平台存在服务条款与法律风险，优先走官方 API 或合作渠道。
3. **分布偏差**：Shopee（东南亚）、ABO（美国）、Retail-786k（欧洲传单）与国内平台的品类、拍摄风格、标题习惯差异明显，不建议作为主评测集。
4. **噪声**：AliProducts 训练集为爬取噪声标签，仅验证 / 测试集可靠；Shopee 同 label_group 内可能混有不同配色。
5. **主体定义差异**：Retail-786k 的“实体”是比价等价类（更宽），DeepFashion2 的“身份”是同款服装（更窄），与本规范 G1 的“同类别同用途”不完全一致，复用时要重新映射。

---

## 6. 数据来源链接

- Products-10K：https://products-10k.github.io/challenge.html ；Kaggle：https://www.kaggle.com/competitions/products-10k/data
- Shopee Product Matching：https://www.kaggle.com/competitions/shopee-product-matching
- AliProducts：https://tianchi.aliyun.com/competition/entrance/531884/information
- MEP-3M：https://github.com/ChenDelong1999/MEP-3M
- M5Product：https://arxiv.org/abs/2109.04275
- MUGE：https://tianchi.aliyun.com/dataset/107332 ；https://www.modelscope.cn/datasets/modelscope/muge/
- Product1M：https://arxiv.org/abs/2107.14572
- Real20M：https://github.com/PKU-ICST-MIPL/Real20M_ACMMM2023
- DeepFashion2：https://arxiv.org/abs/1901.07973
- Street2Shop：https://acberg.com/papers/street2shop.pdf
- Retail-786k：https://www.retail-786k.org/ ；https://zenodo.org/record/7970567
- RP2K：https://www.pinlandata.com/rp2k_dataset
- Amazon Berkeley Objects：https://amazon-berkeley-objects.s3.us-east-1.amazonaws.com/index.html
- Amazon Reviews'23：https://amazon-reviews-2023.github.io/
- WDC Products：https://webdatacommons.org/largescaleproductcorpus/v2/index.html
