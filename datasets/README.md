# 低光图像增强实验语料

[清单](manifest.json) 列出 7 篇论文的题名、作者、年份、arXiv 编号、代码链接和预期 PDF 相对路径。仓库不分发论文全文或私人笔记。

请从作者或出版方获取有权使用的英文原版 PDF，按清单中的 `pdf_rel_path` 存放，例如 `datasets/papers/CWNet.pdf`。页码依赖论文版本，评测前请核对原文。论文和第三方代码各自适用原权利人的许可条款。

[开发配置](../experiments/configs/dev.toml) 使用 [6 道开发题](../experiments/questions/llie-dev.jsonl)。[保留测试配置](../experiments/configs/test-locked.toml) 指向本地题集，该文件未随仓库发布。请用独立测试题评估最终效果，避免用保留题调参。
