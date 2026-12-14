# SUBMISSION — 系列图素材与风格统一

## 好任务

本作品面向论文或研究汇报中一组**已有文本 SVG**的同类对象画法、图标、配色、字体和线宽不统一，以及新增图需要复用既定视觉规则的问题。输入是真实系列 SVG、对象/stage 说明、获批准 SVG 素材及数量、slot 和参考 style；期望输出是实际统一的可编辑 SVG、PNG 预览、asset-to-stage 映射、style config、保留性/变更审计和动态 result。此举值得做是因为它同时解决“看起来像一套图”和“科学内容没有被改坏”两个必须同时成立的要求。

不处理凭空设计科学图、猜测缺失素材、自动把栅格图/PDF冒充为语义可编辑 SVG、未经批准的替换对象。没有生图工具时不虚构调用；无 safe SVG 路径或不能证明科学保留时明确 partial/failed。

## 好作品

`SKILL.md` 要求先读实际 task/case/materials/output_contract，再建立 spec。`resources/unify_series.py` 只改白名单视觉属性，将真实批准 SVG 内联成 symbol/use，应用全局 rules 到每幅原图和新增图，CairoSVG 实际渲染 PNG，保存逐图 mapping、style、preservation、changes、run、冻结 spec/input 和 reproduce。已有干净 SVG 不走生图重画。

`resources/verify_series.py` 独立于绘图器比较原/新 XML，剥离的仅是 spec 授权素材 envelope；它逐项检查 text/tspan、path d、node/connector、g/非视觉结构、viewBox/orientation、素材源哈希/stage/数量、最终级联样式及 PNG 签名/CRC/尺寸/hash。`resources/harbor_case.py` 复用给定适配器，按官方 output_contract 动态补字段、保留 unresolved null 并输出真实 artifact 清单。正式流程只有 inspect、unify、verify、finalize 四条命令。

## 好效果

实际本地执行了 **26/26 unittest**：三张 synthetic 系列图包含横竖 orientation、原初不同字体/颜色/线宽、共享同一 reactor 图标与一张新增图；成功核验了 SVG 文本/tspan、path/node/connector/g 保留、每图素材一次且系列共三次、真实 PNG、风格统一及新增图配置复用。负例覆盖文本、tspan、path d、viewBox、transform、未批准素材、素材漏用、PNG 载荷/尺寸记录篡改、缺素材、未批准新对象、非视觉样式规则、缺官方字段及合同假路径。动态合同成功路径和 Harbor selftest 也已运行，reproduce 重跑得到字节一致的 SVG/PNG/style/changes，并通过独立核验。

未运行官方案例、未声称基准增益或官方分数；synthetic 不是案例答案。已知限制：仅支持文本 SVG 和声明空 slot 的矢量素材，selector 是简单子集；不自带生图或语义矢量化。CairoSVG 不可用时不能产生 required PNG；字体声明一致不证明字体安装/字形覆盖。hash 不是可信签名，最终科学含义与排版仍需人工目视复核。运行 PNG、result 与渲染示例均不预提交在 Skill 文本包中。
