# DEV Community 灰色文献检索脚本

本包摘自 2026 年 7 月 AI 原生应用开发组织结构研究。Python 源码、测试和依赖清单保留原样。本说明为此次整理时补写。

## 先看哪些文件

- `src/main.py` 是 DEV 主入口，负责检索、获取全文、导出 Excel、JSON、PDF 和日志。
- `src/retrieval.py` 中的 `TASKS` 列出检索词，`run_retrieval` 负责执行检索。主入口使用 `api_results` 模式。
- `src/dev_api.py` 负责访问 DEV 的 Forem 接口、控制请求间隔和重试。原脚本可从环境变量 `DEV_API_KEY` 读取密钥。
- `src/export_single_tag_results.py` 另行导出单个标签的结果。它会查 10 个标签，研究汇总只取其中 5 个。
- `src/prepare_final_selection_dataset.py` 中的 `DEV_TAG_SOURCES` 和 `DEV_KEYWORD_SHEETS` 指定最终采用的 5 个标签和 6 组关键词，按规范化网址合并去重。

## 运行

需要 Python 3.11 或更高版本。请解压到新目录，在含有 `requirements.txt` 和 `src` 的目录里打开终端。原脚本使用固定文件名，直接在旧数据目录运行会覆盖同名结果。

安装依赖并运行离线测试。

```sh
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m pytest -q tests
```

需要重新联网采集时，依次执行下面两条命令。第一条会批量下载全文并生成 PDF，耗时可能较长。

```sh
python -m src.main
python -m src.export_single_tag_results
```

只合并 DEV 数据时，执行下一条命令。它临时跳过原脚本中可选的 Medium 输入。

```sh
python -c "from src import prepare_final_selection_dataset as d; d.MEDIUM_FILES = []; raise SystemExit(d.main())"
```

检索表和原文保存在 `output`，单标签结果在 `output/single_tag`，去重表在 `output/final_selection/deduped_screening_records.csv`。单标签脚本和合并脚本保留原电脑的 Downloads 路径，用于比对外部 CSV 或读取 Medium 表，缺失的外部表会跳过。

## 历史结果

2026 年 7 月的主工作簿中，前 6 张表是双标签交集，当时均为 0。研究采用第 7 至 12 张表的 27,029 条关键词记录，以及另外导出的 373 条单标签记录。共计 27,402 条 DEV 记录，按网址去重后为 18,917 篇。平台内容会更新，重新联网检索的数字可能变化。本包只含代码、依赖清单和说明。
