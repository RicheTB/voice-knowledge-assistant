# DEV013 CSS hover 增量只读复核

结论：**样式改动范围、hash及选择器层叠对照通过。** 保留此前UI-R1的94项行为签收，不声称本轮重跑行为测试或实际浏览器验收。主负责新构建hover/窄屏观察。

与本人R1签收快照中整个client文件hash逐项对比，只有`src/styles.css`发生变化；其余client源码/测试/README、package.json、package-lock.json均未变。核对前后源码没有漂移，ChatPanel.tsx/chat.test.tsx仍保持冻结：

- ChatPanel.tsx：`bc1c1f34ca3192cb40a7f18698af8b0ea148651b0e3bbc685b3429946e20476a`
- chat.test.tsx：`3807fb0d3d042d941e7bca916869e488c8ff9f2a2dd19ea735f49e4d7b29cddf`

styles.css：
- 前：`1c18363e21f3ca534674329e3a39fd21f648fe981c6dc1cd3e93caa1d1dc5cb3`
- 后：`b8ecb67d7caa06095b34b0817ce2ad28b0841603f162480eb2489115a1e35f68`（与用户给定值一致）

差异严格只有原hover选择器替换为以下二者；背景色仍为原#28514d，没有其他CSS变化：

```css
button.button-primary:not(:disabled):hover,
.view-tabs button[aria-pressed="true"]:not(:disabled):hover {
  background:#28514d;
}
```

全局button:not(:disabled):hover specificity为(0,2,1)，原selected样式也是(0,2,1)，而全局规则在后，解释了选中白字按钮hover时浅底覆盖。新primary为(0,3,1)，新selected hover为(0,4,1)，均压过全局规则，保持深底白字。未选中按钮不匹配新增selected选择器；两规则均排除disabled。disabled opacity/cursor、focus-visible outline、布局/媒体查询、颜色值和!important情况逐字保持原样。源色白字/#28514d静态计算对比度约8.84:1；这不是浏览器computed-style结果。

已只读核对实际dist/index.html引用index-DNUwFMRP.css与index-BbfNhs7D.js，文件存在，编译CSS包含上述选择器与#28514d；各产物SHA256见execution-receipt.json。作者hover-build.log明确npm run build/typecheck通过；这是**读取作者构建证据**，本复核没有执行build、typecheck或测试。

本轮实际执行：只读源码hash、精确文本差异、CSS specificity/静态颜色对照、产物存在/引用/编译规则核对，并写本临时目录报告。未改仓库、未运行94/SDK/PG/网络/provider，也未改旧报告、旧探针或失败原件。原71作者+23独立=94通过仍归于上次R1冻结版本的实跑；本轮只确认行为文件无变化。

保留证据：source-before/after.json、styles.before/after.css、styles.patch、execution-receipt.json及作者hover回执/hash/build日志的独立副本。本次前端CSS只读复核完成，实际hover对比度、disabled/focus和窄屏仍交主在浏览器验证。
