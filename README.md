# Figure series asset/style unifier

本 Skill 对**已有文本 SVG**做确定性视觉层编辑：同一套 asset-to-stage 映射与 style rules 应用于旧图和新增图，科学 XML 结构保持不变。它是实际出图与独立核验工具，不只是提示建议。正式案例入口和命令见 `SKILL.md`；本文档说明配置接口和边界。

## 文件分工

- `resources/unify_series.py`：读取 spec 和真实 SVG，修改白名单 presentation attributes/同名 inline declarations，把已批准 SVG 作为 `defs/symbol/use` 插入空 slot，使用 CairoSVG 渲染 PNG，并冻结输入、写审计及复现文件。
- `resources/verify_series.py`：不导入绘图器，重读原图、素材与输出；只剥离 spec 授权的 asset envelope 后做 XML 结构对比，同时检查样式、素材数量、PNG 和结果合同引用的实际文件。
- `resources/harbor_case.py`：复用的本地 Harbor inspect/finalize 适配器；动态读取 `output_contract`，缺字段保持 null/partial，列出实际 artifacts 与输入 provenance。
- `synthetic/`：三张自带 series spec、原始 SVG 和同一 reactor 图标。它们仅证明接口，不是官方案例答案。
- `tests/test_series.py`：成功、复现和篡改拒绝回归；渲染文件只在测试临时目录。

## Spec 数据结构

以 `synthetic/series_spec.json` 为完整可运行例：

```json
{
  "case_id": "actual-case-id",
  "series_id": "stable-series-id",
  "base_dir": ".",
  "export": {"preview_required": true},
  "assets": {
    "reactor": {
      "path": "materials/reactor.svg",
      "sha256": "optional-lowercase-sha256",
      "stages": ["reactor"],
      "expected_per_figure": 1,
      "expected_total": 3
    }
  },
  "style": {
    "allowed_attributes": ["fill", "stroke", "stroke-width", "font-family", "font-size", "class", "marker-end"],
    "palette": ["#FFFFFF", "#111111", "#333333", "#0072B2"],
    "fonts": ["Arial, Helvetica, sans-serif"],
    "font_sizes": ["16px", "20px"],
    "stroke_widths": ["2", "2.5"],
    "rules": [
      {"selector": "text", "attributes": {"font-family": "Arial, Helvetica, sans-serif", "font-size": "16px"}},
      {"selector": "[data-style-role=node]", "attributes": {"fill": "#0072B2", "stroke": "#333333", "stroke-width": "2", "class": "unified-node"}}
    ]
  },
  "figures": [
    {
      "id": "stage-a",
      "stage": "reactor",
      "operation": "restyle",
      "source": "materials/stage-a.svg",
      "output": "unified/stage-a.svg",
      "preview": "previews/stage-a.png",
      "placements": [{"slot": "reactor-icon", "asset_id": "reactor"}]
    }
  ],
  "result_fields": {
    "unified_svgs": ["unified/stage-a.svg"],
    "png_previews": ["previews/stage-a.png"],
    "asset_map": "asset-map.json",
    "style_config": "style.json"
  }
}
```

`base_dir` 相对于 spec 所在目录；输入可用绝对路径。`output/preview` 必须是 output-dir 内的安全相对路径。图 ID 唯一，输出路径唯一。`result_fields` 的键必须与真实案例 `output_contract` **原字段名**一致，不能用自行 invented schema 替代官方字段。基础字段还包括 `figures/asset_map/style_config/preservation/changes/run/reproduce`。

### 素材 slot 合同

原图须自行带有获授权的空容器，例如：

```xml
<g id="reactor-icon" data-asset-slot="reactor-icon" transform="translate(288 182)"></g>
```

slot 在原图出现且仅出现一次，无子节点、无实质文本；其 transform 是冻结布局的一部分。placement 只能向此容器放一个 `<use>`。asset SVG 必须有 `viewBox`，用真实 `width/height`（缺省时取 viewBox 宽高），支持 placement 自有 `x/y/width/height` 尺寸元数据。脚本不移动 slot。同一 asset 的多处复用用多个 slot/placement 明确声明。

只允许内联矢量 SVG 素材；script、foreignObject、image 和外部 href 被拒绝。asset ID、stage、每图/全系列期望数量均核验。symbol 内 ID 若与图稿冲突则失败而不是悄悄改科学节点 ID。已带 `data-asset-id` 或本工具 generated-defs 的图不作为 clean original 重跑；始终从冻结原图运行，以保证确定性。

### Selector 与样式级联

支持 `*`、tag、`.class`、`#id`、[attribute]、`[attribute=value]` 及同元素组合（如 `rect.node`），不支持逗号、后代/子代 combinator 或完整 CSS 引擎。rules 按列表顺序执行，后者对同属性覆盖前者。建议官方案例先用稳定的 `data-style-role` 标记同类对象再配置规则。

默认可修改集合包括 `fill/stroke/stroke-width/font-family/font-size/class/marker-start/marker-mid/marker-end/opacity/fill-opacity/stroke-opacity/stroke-linecap/stroke-linejoin/stroke-dasharray/color/stop-color/stop-opacity`；spec 可缩小但不能扩大。目标属性同时镜像为 inline declarations，以压过普通嵌入 CSS，非视觉声明保留；`!important` 无法保证计算样式，因此拒绝。`style.json` 导出同一规则与许可 palette/fonts，新增图继续引用它对应的 spec。

## 输出契约与状态

标准输出：

| 文件 | 内容 |
|---|---|
| `unified/*.svg` | 文本、tspan、path 和 g 仍可编辑的 XML SVG |
| `previews/*.png` | CairoSVG 实际渲染，保留源像素尺寸 |
| `asset-map.json` | asset 源/哈希/symbol/stage 以及逐图 slot 映射和数量 |
| `style.json` | 可复用白名单、rules、palette/fonts/尺寸与线宽 |
| `preservation.json` | 原/新 hash、viewBox/orientation、科学对象计数、PNG hash/尺寸 |
| `changes.json` | 逐元素 presentation 或 inline-style 变更旧值/新值 |
| `run.json` | 运行状态、版本、输入与 frozen spec 哈希、核验状态 |
| `series_spec.json` + `input/` | 可重跑的冻结相对路径 spec 和原图/素材 |
| `reproduce.py` | 默认向新目录重跑 unify + verify |
| `verification.json` | 独立 check/error 明细 |
| `result.json` | case_id、真实产物、sources/uncertainty、官方字段与状态 |

运行 `python reproduce.py NEW_OUTPUT_DIR`。复现应在相同 CairoSVG 环境下得到字节一致的 SVG、PNG、style 和 changes；asset-map/preservation 的冻结输入路径可不同，科学 hash 和数量仍一致。`run.json` 含时间戳，不参与字节一致性声明。

verify 通过且无 null 官方字段时为 `passed`；字段缺失或 preview 未完成时为 `partial`；结构/素材/PNG 核验失败为 `failed`。finalize 的返回 1 和 `contract_complete=false` 不可忽略。合同字段若看似文件路径，verify 还检查它在 output 内真实存在。

## 独立核验覆盖

- 每个 text/tspan 的内容与 tail，path ID/d，connector 身份和数量，node/tag 数，g 及全部非视觉 XML 属性。
- `viewBox` 字符串和 landscape/portrait/square；transform 等布局变化会失败。
- 唯一 generated defs、真实 asset 源文件/哈希/symbol 内容、slot 中唯一 use、精确 use 属性、stage、逐图与系列数量。
- ordered rules 最终值、inline 冲突、许可颜色/字体/字号/线宽。
- PNG 8 字节签名、IHDR/IDAT/IEND、逐 chunk CRC、尺寸、SHA-256；不是只查扩展名。
- changes 中仅允许视觉属性，合同路径非空且文件真实。

## 测试与限制

本地回归：

```bash
python -m unittest discover -s tests -v
python resources/harbor_case.py selftest
```

当前 26 个 unittest 均实际执行，覆盖三图/新增图成功与真实 PNG、text/tspan/node/path/connector/orientation 保留、同素材数量、复现，以及文本/tspan/path/viewBox/transform/未批准素材/素材漏用/PNG/尺寸记录篡改、缺素材、未批准新资产、非视觉 style rule、动态合同成功/缺字段/假路径和 Harbor selftest。保留人工渲染示例应在 Skill 包外的检查目录生成。

限制：不直接发明科学内容；不把 PDF/PNG 自动变成语义可编辑 SVG；不内置生图模型；只支持上述简单 selector、SVG vector asset 和声明 slot，不支持含 `!important` 的待处理 CSS；不生成原图没有的 marker 几何；未批准/缺失对象诚实失败。无 CairoSVG 时可产 SVG 但不能产真实 PNG，required preview 因而未完成。字体核验检查声明一致性，不证明主机安装或所有字形覆盖，仍须目视检查。hash 是篡改检测链而非可信数字签名，科学含义与最终排版仍需领域人员复核。
