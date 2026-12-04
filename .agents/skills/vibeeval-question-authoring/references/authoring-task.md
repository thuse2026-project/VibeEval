# 出题任务与上传格式 v1

考官从 VibeEval「我的题库 → 新建出题任务」复制任务说明，携带 `author_` 任务编号和返回地址。一次下载的 Skill 可以复用。在同一个任务下可规划同仓或跨仓的任意多道题。题库任务组织本批工作；同仓开关仍由组卷决定。

## 本次计划

根据已有内容列出题目编号、题型、仓库与版本、考查目标。考官可先只确认一道，也可后来加题。题目编号在同一任务内唯一，建议使用 `q1`、`q2`。同仓同版本信息可以共用，题面和评分逐题确认。最初未给题数时，问要先做一道还是先规划多道；已经明确时直接回显。任务说明是关联信息，Agent 的对话进度不等于平台状态。

## 单题包

每题保存一份按模板编写的 UTF-8 `QUESTION.md`，包含原始信息表、阶段与提交、两段公开材料、私有评分与验证及审核记录。上传版状态行写为 `状态：可交付`，信息表按编号分别填写 C1–C5 和对应题型各项，每行均填写最终值、来源与成稿位置。ZIP 根级包含 `manifest.json` 和 `QUESTION.md`。附加的已选材料放在 `materials/`，不要直接打包整个仓库。压缩包上限 1 MiB，解压内容上限 4 MiB，最多 64 个文件。使用所附的 Python 标准库工具生成：

```sh
python scripts/pack_question.py --task author_0123456789abcdef0123456789abcdef --item q1 --kind repository_understanding --title "读懂默认表读取" --repository "TinyDB" --version edff96aeb2616402e9489d46e90a592c05565621 --question QUESTION.md --output q1.zip
```

任务值使用考官复制的真实编号。版本可用已核实的 Git 完整提交号，或 `sha256:` 加 64 位快照摘要。题型值为 `repository_understanding`、`code_review`、`feature_extension`、`bug_fix`。可用 `--materials` 传入只含本题所需材料的目录。附加文件的公开或私有归属在命题文档中列出。

清单字段为 `schema_version`（固定为 1）、`task_id`、`item_key`、`title`、`kind`、`repository` 和 `source_version`。平台据任务和题目编号定位上传记录。修正失败项时保持同一 `task_id` 和 `item_key`。已入库的题包保留原件，同一文件重传可安全复用原结果；另一道题使用新编号。

在回复中列出每道题对应的文档路径、ZIP 路径和返回上传页面。可先上传任意一道完成的题。缺少关键材料的题先列在待补齐清单里，补齐再生成上传包。平台收到包后才知道这道题的导入状态。导入通过代表已存入私有题库，可下载原件；用于真实考试还需要题型运行与评分资源接入。
