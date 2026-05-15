# Conference PDF Parse

从顶级学术会议发表的论文PDF中提取正文和引用信息。

## 覆盖会议

**58个A/B类顶级会议**，按5个格式族组织：

| 格式族 | 代表会议 | 引文格式 | 覆盖数 |
|--------|---------|---------|--------|
| ACL | ACL, EACL, EMNLP, NAACL, COLING | 单栏 author-year | 5 |
| ICML | ICML, NeurIPS, ICLR, AAAI, IJCAI, VLDB | 双栏 author-year (&) | 6 |
| CVPR | CVPR, ICCV | 双栏 数字 [N] | 2 |
| ACM/IEEE | SIGMOD, SIGCOMM, PLDI, S&P, CCS 等 | 双栏 数字 [N] | 40 |
| USENIX | OSDI, NSDI, USENIX-ATC, USENIX-Security, FAST | 双栏 author-year | 5 |

## 项目结构

```
conference_pdf_parse/
├── acl/                    # ACL格式族 (单栏 author-year)
│   ├── acl_extract_bib.py
│   ├── acl_extract_markdown.py
│   ├── compile.sh
│   └── acl_latex.pdf
├── icml/                   # ICML格式族 (双栏 author-year &)
├── cvpr/                   # CVPR格式族 (双栏 数字)
├── sigmod/                 # ACM格式族 (双栏 数字)
├── osdi/                   # USENIX格式族 (双栏 author-year)
├── _templates/             # 共享模板 (ACM, IEEE, USENIX)
├── [53个其他会议]/          # 各含2个提取脚本 + 测试PDF
├── pyproject.toml          # Python项目配置 (uv + pymupdf)
└── .venv/                  # 共享Python虚拟环境
```

## 提取功能

每个会议目录包含两个提取脚本：

- `*_extract_markdown.py` — 从PDF提取正文，输出 Markdown
- `*_extract_bib.py` — 从PDF提取引文和参考文献，输出 JSON

## 环境要求

- Python 3.12+ (uv 包管理)
- pymupdf (PDF文本提取)
- texlive (模板编译，可选)

## 快速开始

```bash
# 安装依赖
uv sync

# 提取ACL论文正文
uv run python acl/acl_extract_markdown.py acl/acl_latex.pdf

# 提取ACL论文引用
uv run python acl/acl_extract_bib.py acl/acl_latex.pdf
```

输出文件写入各会议目录下的 `output/`：
- `body.md` — Markdown格式正文
- `citations.json` — 引文映射及频次
- `references.json` — 结构化参考文献条目
