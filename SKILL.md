---
name: weekly-skill
description: 对文本SVG科研系列图执行可复核的素材复用与风格层统一，保留科学文本、tspan、节点、连接、viewBox和横竖方向，交付可编辑SVG、真实PNG、asset-to-stage映射、样式配置及动态Harbor结果合同；新增图沿用同一规则。
---

# 系列图素材与风格统一

## 先读真实案例，不套示例

**`/input/task.md`、`/input/case.json`、其中 `output_contract`、随案对象说明与获授权素材优先于本文件、synthetic 和任何通用审美。** 先阅读这些文件及 `/input` 实际材料，辨认每幅图的 source、stage、待新增/替换关系、指定对象与数量、参考样式、必需格式；记录原始文件哈希。正式结果写到 `/app/output`，配置和中间核对写在 `/app/work`。

先核对 `environment/resources.yaml` 和实际可用工具。环境没有生图工具就如实走 SVG 路线或报限制，绝不虚构模型调用、素材、授权或完成状态。只读本地材料，不下载替代素材。

## 冻结内容与可修改层

以下内容逐图冻结：科学文本及每个 `text/tspan` 的内容、对象/node 数、`path d`、connector 数与身份、`g` 层级、元素位置/transform、画布尺寸、`viewBox`、横/竖 orientation，以及案例指定保留的其他结构。不得借统一风格改名、增删科学对象、重排布局或改变数据含义。

只允许配置明确批准的视觉属性：`fill/stroke/stroke-width/font-family/font-size/class/marker-*`，以及白名单内的透明度、线帽、线连接和虚线属性。脚本拒绝把 `d/viewBox/transform/x/y/width/height` 等结构项放进样式规则。目标属性同时写入 inline style 以压过普通嵌入 CSS，非视觉声明保留；无法保证计算样式的 CSS `!important` 明确失败。

适合编辑的文本 SVG **必须优先使用确定性 style-layer 编辑，不调用生图模型重画**。对新增/替换图也复用同一配置；其原始科学内容必须来自官方案例，不能由 Agent 猜测。

## 建立两份可复用配置

按 `README.md` 和 `synthetic/series_spec.json` 写 `/app/work/series_spec.json`：

1. `assets` 是获批准素材的唯一清单：稳定 `asset_id`、实际 SVG `path`、可选 SHA-256、允许 `stages`、`expected_per_figure/expected_total`。每个素材解析自真实文件；缺文件、哈希不符、外链/脚本、未声明 ID 或 stage 错配均失败。
2. 每幅原图预留且只能预留一个空的 `data-asset-slot` 放置某次获批准素材。`placements` 把 `slot→asset_id→symbol/use` 明确绑定；不写 placement 就不得偷偷加图标。数量必须等于案例要求。新增无槽位对象、缺槽位、缺素材、少放/多放均报 `partial/failed`，不得伪造相似图标补足。
3. `style` 统一字体链、字号、色板、线宽和同类对象画法。`rules` 用简单 selector（如 `[data-style-role=node]`、`text`、`.class`）映射到视觉属性；按顺序后者覆盖前者。`palette/fonts/font_sizes/stroke_widths` 是核验许可集，涵盖原图保留的相关视觉值。
4. `figures` 列出每图真实 `source`、安全相对的 `output/preview`、`stage`、`operation` 和 placements。原先横向必须仍横向、原纵向仍纵向。新图作为同一列表的一项继续沿用 rules 和 assets。
5. 按真实 `output_contract` 原字段名设置 `result_fields`，值绑定将实际生成的相对路径或路径列表。字段不认识时保留 null，由 finalize 报 unresolved；不能猜字段含义或用虚构文件填满。

## 四条正式命令

先冻结真实案例与输出字段清单：

```bash
python /skills/weekly-skill/resources/harbor_case.py inspect --case /input/case.json --task /input/task.md --out /app/work/harbor_context.json
```

根据检查到的材料完成配置后，实际生成 SVG/PNG 和审计文件：

```bash
python /skills/weekly-skill/resources/unify_series.py --spec /app/work/series_spec.json --output-dir /app/output --case /input/case.json --task /input/task.md
```

独立核验必须零 error；若失败，回到原图与配置修复，不得修改核验规则掩盖问题：

```bash
python /skills/weekly-skill/resources/verify_series.py --spec /app/work/series_spec.json --output-dir /app/output --report /app/output/verification.json
```

核验器会更新 result 的 `status=passed/partial/failed`。检查其报告和官方字段绑定后执行：

```bash
python /skills/weekly-skill/resources/harbor_case.py finalize --case /input/case.json --task /input/task.md --output-dir /app/output
```

`finalize` 返回 1 表示官方字段仍缺失，状态必须保持 partial，不能当作成功。最终阅读 `result.json`，确认 `case_id/contract_complete/artifacts` 和来源、限制真实。

## 生图工具的严格兜底边界

仅当案例要求新增/替换视觉且没有可维护的文本 SVG 路径、实际环境又提供生图工具时才使用。调用输入必须包括原图和获批准素材；提示逐项要求保留全部文本、节点和 connector 数、连接关系、横竖 orientation，只复用指定素材及数量，不改科学数据。输出后仍须得到带真实文本/结构的 editable SVG 和 PNG，并用同一核验器或等价的独立逐项检查复核。图像生成结果不能自动视为结构正确，也不能把栅格图改扩展名冒充 SVG；无法构建或证明可编辑结构时交 partial/failed 和限制，而非假装完成。

## 交付与验收

每图交付 `unified/*.svg` 与真实 `previews/*.png`（案例另有命名则从其约定），另有 `asset-map.json/style.json/preservation.json/changes.json/run.json/reproduce.py/series_spec.json/result.json/verification.json`。核验器直接比较原/新 XML，检查文本/tspan、node/path/connector、g/非样式属性、viewBox/orientation、素材源哈希与数量、统一字体/颜色/线宽，以及 PNG 签名、chunk CRC、尺寸和哈希。

打开三张或全部 PNG 目视复核文本可读、图标未缺、方向未换、连接无遮挡；机器通过不代替此步。`reproduce.py` 默认写入新目录，用冻结 inputs/spec 重跑，不覆盖已核验交付。提交包不含运行 PNG、正式 result 或预做案例答案。
