# 阶段 0 第二轮复验记录 · 2026-12-17

基线为 [PR #19](https://github.com/thuse2026-project/VibeEval/pull/19) 的 `e582de5`，在 `codex/opencode-authoring` 的 `a731ab1` 上接续。先读[交接](../HANDOFF.md)和[设计第 6、8 节](../design.md)。本文记录本机隔离试验。没有发布到共享环境，也没有为正式上传注册绑定器。下文涉及的私有材料和模型过程只保存在本机 `runtime/phase0`，第二轮文件名均相对其中的 `retest/`。

## A　命题链路能重复到哪一步

核对首轮原件 Markdown、ZIP 和包内文档，摘要与交接相符。复跑两份旧探针，均复现首次 pending、建房 409、受限绑定后指定测试分 93 与发布锁定。重读初稿还看到公开问答混有评分依据。首轮交付版已清理。重放时避免把同一考官已授权的相同版本当作新上传成功。

第二轮用 Windows OpenCode 2.5.1、原命题 Skill 与真实 DeepSeek Flash。平台脚本扮演考官并编排独立会话，工具限于 skill、read、grep、glob。没有开放 shell、原生子任务或自动发布。

| 本机证据 | 观察结果 |
| --- | --- |
| `interview.messages.json` | 批量写入题从候选范围收缩到只考 insert_multiple。进程重启后同一会话继续，按改口起草、修订。首轮回复要查消息历史，末次正文文件会被覆盖 |
| `pre`、`pre2`、`post`、`post2`、`post3` | 起草前补充信息后获通过。交付前发现缺少 MemoryStorage 约束、同实例重试和给分口径等问题。修订后不同审核对材料充分性仍有分歧。`checked.md` 留作待验证草稿，未给它生成可考试版本 |
| `blind` | 对首轮错误的 `draft2.md` 另开盲审，仅调整任务标识，仍判通过。固定源码实跑容量 2 的 ABACBA 只有第 3 步命中。独立会话减少上下文干扰，不能保证事实正确 |
| `scope`、`feature`、`history` | 代码审阅能指出编号问题依赖业务约定，业务拓展追问无副作用的边界，历史修复缺版本和封顶条件时要求补齐。只验证到访谈与分析，多题统一调度、完整文档与交付还未验证 |
| `events-online.jsonl`、`events-offline.jsonl` | 10 个不同会话共 12 个成功用户轮次、188 次完成的工具调用。逐会话检查原 Skill 调用、三份资料、源码索引和 table.py 的实际读取。在线分页与离线重放结果逐字节相同。会话留痕并不证明授权、结论或考官确认 |

[固定源码复验](verify_tinydb.py)与 `facts.log` 记录了关键反例。先插入一个普通字典再遇 None 时，存储未写入，实例分配器却已推进，同一实例重试得到 [2]。两个显式编号 8 冲突时同样没有写入，重试得到 [1]。审核要明确初态、存储、输入、异常、写入次数和后续操作。结论必须对应同一快照和修订，证据不一致就保持待验证。禁止用模型自述的执行结果替代平台实跑。

### 运行边界与费用

Windows 访谈最初读到了任务目录里的 opencode.json，文件没有密钥。随后显式禁止读取该文件。只切换 HOME 仍可能发现宿主 Skill。不能把用户级配置、任意仓库的插件或服务器凭据带入任务。

[隔离复验](isolate_opencode.py)使用 Linux x64 2.5.1，npm 包校验通过，二进制 SHA-256 为 `68a16c6e3c1ee6d1872bfdc8d5f42aeedfed863cfff3fc4a69e895678d9e025b`。两个独立 runsc 容器各有私有持久目录和临时随机认证，容器只共享只读的干净五文件 Skill 与权限配置。UID 1000、只读根目录、网络关闭、无模型凭据。两边核实版本、Skill 路径、正文和原件指纹，未认证返回 401，跨库按会话 ID 查询返回 404。无模型访问时提交一条消息，终态 failed。强制移除容器，用同一份私有状态新建后，找回相同会话和同一失败事件，用户消息仍只有一份，另一会话正常。`cli.log` 有结果。

库存接口还列出 browser、opencode、report 三个内置 Skill。配置中只允许调用命题 Skill。列出与允许调用是两个检查点，仍需带代理联调工具权限。没有在 Linux 命题容器里连接 DeepSeek、测试生成中途断流或未回复表单恢复。真实模型验证在 Windows 进程完成，考生沙箱另行隔离。

| 第二轮 `usage.jsonl` | 上游成功请求 | 输入 | 缓存命中 | 缓存未命中 | 输出 | 按高峰估算 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| OpenCode 命题和审核 | 85 | 1,570,686 | 1,332,352 | 238,334 | 27,885 | ¥0.7530 |
| 考生 Agent 和 Worker | 14 | 52,421 | 24,832 | 27,589 | 12,648 | ¥0.1574 |
| 合计 | 99 | 1,623,107 | 1,357,184 | 265,923 | 40,533 | ¥0.9104 |

按本轮查到的 [DeepSeek 官方计价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 以每百万 tokens 命中 ¥0.04、未命中 ¥2、输出 ¥8 估算。统计含重试、盲审和未通过的草稿，不含首轮 32 次、容器、网络和人工。实际账单与常规单题均价未核算。上游 99 个请求均 HTTP 200，其中包含业务失败。另一次在本地因单次上限拒绝，未转发，随后限制每次最多 8192 输出。实验代理在请求前检查累计 100 次、190 万输入、9 万输出，正式跨任务限额仍需预留与结算。

## B　从候选版本到可回查的成绩

[候选归档](../../../backend/tests/phase0_release.py)只接两类已核对的文字题。原打包脚本将冻结清单放进 `materials/vibeeval-release.json`，包含原文摘要、阶段、题面、答题结构、镜像、文件摘要、评分细则和 Worker 合约。重新打包使内容版本改变，首轮原件保留。动态重打包沿用原件正文内的历史任务编号，只适合本机验证。六项离线测试含权限升级、总分相同但分项错配、缺文件、旧规则、新旧阶段串用和已观察到的私有内容泄露。文本检查只覆盖已知模式。

[试考驱动](../../../backend/tests/phase0_live_trial.py)先按原接口确认待绑定，再仅在本轮测试进程的重传事务注入受信任的已审字节与平台输入。调用原 save_binding 做镜像检查和落库，逐字段核对已有归档，清空内存题面与 spec 后按版本建房。没有直接改 ready 或塞测试分。原接口未对通用上传作任何放行。试考使用隔离数据库，试考用绑定只在那里可见。正式试考成功凭据、考官确认和短事务入库仍待实现。

| 题面与版本前缀 | 实际检查 | 成绩 |
| --- | --- | ---: |
| 首轮模型《Table 查询缓存》 `authq_3bf6597` | 重打包，完整答案、部分正确且有错误、全空白三次独立提交 | 100 / 25 / 0 |
| 同一模型题，Chrome | 前四问正确、第五问错。考官页面采纳 8 个 10 分和 2 个 0 分 | 80 |
| [手写编号题](manual.md) `authq_d013e63` | 真考生只读 Agent 搜索并读取 table.py，切阶段后撤权。两次不合法的工具参数曾被拒绝，后续调用成功 | 100 |
| [手写审阅题](review.md) `authq_4be764d` | 阅读与报告两阶段均禁用 Agent、终端及笔记。结构不全的报告 422，合格报告按位置 20、触发 30、表现 30、根因 20 评分 | 100 |

三题共同使用清单核对过的 `edff96a` 原始只读快照。审阅题仅借用既有阶段权限模板，考点来自真实代码，没有替换为旧审阅题的改造源码。手写样例的交付状态只作解析测试，未经过真实考官批准。全套试考通过 FastAPI 测试装配与 StageSandboxAdapter 操作独立 Docker 引擎，Linux 另测了有进程边界的 StageSandboxRuntime。公开阶段材料、可读文件、越权写入、测试入口、笔记、提交回执、独立细则和原文引用均做了检查。

真实 `r2_marking_worker.sweep` 能从动态卷回执发现任务，在考官获取材料前开始评分。完整、部分、空白的期望区间分别是 85–100、10–35、0。复核后发布，重跑 Worker 没有重复评分，再改分返回 409。分数校验与审核样本数量有限，尚不能据此判断普遍评分准确性。

- 首次缓存试考连续两次 UNEXPECTED_EVIDENCE，正确进入 needs_review。原 [Worker](../../../backend/app/grading/four_worker.py) 将编程引用说明发给文字题，且曾依赖 q1. 等前缀判断证据类型。新增动态纯文字合约 `r2-text-v1`，按实际 interview 状态验证，限定 evidence 为空并保留逐项原文引用。固定卷、编程问答、已有重试沿用原提示和结构。失败版本 `authq_02e34eb` 未发布。日志见 `series.log`。
- 部分正确答卷在删除容器时遇到一次 Docker 409，表现为 RESOURCE_CLOSE_FAILED。进程重开后推进同一次提交，复用封存结果，没有改库、重复交卷或重建答案。驱动后续按真实重试时间轮询。见 `fixed.log`、`recovery.log`、`empty.log`、`manual_live.log`、`review_trial.log`。
- Chrome 1440×900 经入场页、阅读源码、存笔记、切阶段、填写五问、刷新恢复、交卷，再从考官端打开阅卷、检查引用、采纳、保存、发布、刷新确认总分和锁定。见 `output/playwright/{source,recovered,submitted,mark,reopen}.png` 与 `webmark.log`。未见私有规则。未登录检查 401 和本次未挂载的预览模型路由 404 不阻塞操作。第二轮未改前端，未重跑前端全套测试。

### 独立回放与编程侧证据

[独立回放程序](../../../backend/tests/phase0_replay.py)在新的只读事务里，从外部留存的六份交卷摘要重新核对归属、原件、清单、实际工作区、封卷内容、完整 Worker 输入摘要、建议引用、考官采纳和最终发布哈希。六份全部一致。另在禁用自动刷新的只读事务里分别改动内存里的镜像、评分点、规则摘要、发布总分，四次均拒绝，重新读取原件后恢复通过。该工具限定单题、单一来源、直接采纳建议的试验数据，不提供防篡改签名。正式版本应把试考回执、审核的修订和归档摘要共同绑定，重放通过不等于授权发布。

[行为对照](verify_history.py)用裸仓库逐个读取固定 blob。核对 [TinyDB 上游修复](https://github.com/msiemens/tinydb/commit/74ab5f770e819570f5071f6642a7610054868536) 的父提交 `00641c7`、修复 `74ab5f7` 及考试快照 `edff96a`。将单份源码与固定观察程序送入一个新建的无网 runsc 容器，预期值由父进程比对。每组 3 个版本，合计 6 个容器。

- 历史修复依次测试迭代器失败、编号冲突、非映射、已有两条记录时输入非法、单条 JSON 序列化失败、批量 JSON 序列化失败。下一次编号依次为缺陷版 [3,2,2,4,2,3]、仅处理 ValueError 的部分修复 [1,1,1,3,2,3]、上游修复 [1,1,1,3,1,1]。正常混合输入三个版本都是 [1,8,9]。
- 业务拓展以 MemoryStorage 的 preview_ids 为手工实验约定。空批次、普通批次、已有记录、显式编号、非法输入共五个观察项，同时比较记录数和后续编号。原版、简单序列实现、手写对照实现分别符合 0、2、5 项。
- 这里只验证已知源码上的区分能力。尚未从任意仓库构建环境、派发新编程题、对不可信考生代码隔离隐藏用例、独立核算客观分或完成编程面试评分。

## 环境与重放

Windows 侧 Python 与 PostgreSQL 调用方法见[首轮命令](../HANDOFF.md)。在同一个工作树中设好 `$py`、`$root` 和 UTF-8。离线命题审计只读取本机私有捕获，不启动服务、不需要口令。回放命令在首轮 PowerShell 的 try 内、已进入 backend 且 PYTHONPATH 包含 tests、隔离库 55847 已启动时执行。

```powershell
& $py -B "$root/../../docs/opencode-authoring/phase0/check_opencode.py" "$root/retest" interview pre pre2 post post2 post3 scope feature history blind --offline
& $py -B -m unittest test_phase0_release test_four_stage_marks
$receipts = @(
    '6f7cdc2c7608741b816714a1c453002fc0f6b3458f9a96f30ae21c759f608487'
    '25635de007659025ebc88be26d210bfe9394b9f0bb577d225211174807db489e'
    '9f4c309373cbf4ac31c26b99477c38e0123d9a00171aa89e228b95a50c703ecb'
    'ae87a6d905fd03e154dfb11314d32a3e6434400abeb31479cb9d4244f4ba8420'
    'f133d89b010a82dabbe8eb749312b8426ee4dd68afccb3859b06ab487a69b28f'
    '53e7f23662c85b72fedd91e52825fba1fd9c1f3712105a07c87a3af5543f3f8a'
)
& $py -B -m phase0_replay @receipts
```

按上述顺序分别对应完整、部分、空白、Chrome、编号和审阅答卷。`replay.log` 仅列摘要、版本、规则指纹和分数。原始会话、题目、代理、脚本、截图、模型输入及数据库均不得提交。真实带费联调使用 `phase0_live_trial.run(engine, image, source, samples, agent=False)`，samples 每项是一份答案字典与期望区间。须在独立测试库、私有引擎、受限模型代理下显式设置 `VIBEEVAL_PHASE0_LIVE=1`，并启用测试考官接口。私有 `trial.py`、`review_trial.py`、`engine.py` 为本机适配示例，端口、凭据和临时路径需按新环境生成。

WSL Ubuntu 中使用独立 Docker 28.5.2、本次校验摘要的 [gVisor runsc](https://gvisor.dev/docs/user_guide/install/) release-20261214.0 与 Python 3.12.3。引擎未注册为系统服务，无共享 socket 或宿主 Docker 配置。WSL 报 swap 限制不可用，未验证生产资源上限。`trial-images.tar.gz` 私存五个实验镜像，校验文件 `trial-images.sha256`。镜像通过本机最小 Python 文件树和核对过的仓库树生成，仅适合复验。`base.id` 无源码，`image.id` 为原始快照，`review.id` 为旧审阅环境自检用，`cli.id` 包含 Linux OpenCode，`booking.id` 仅用于旧题回归。使用新的专用本地 Docker Unix socket 和独立 DOCKER_CONFIG，确保已配置 runsc 且已安装后端依赖。在 `runtime/phase0/retest` 下运行以下命令。

```bash
set -eu
case "$DOCKER_HOST" in unix:///*) ;; *) exit 1 ;; esac
export VIBEEVAL_PHASE0_LIVE=1
sha256sum -c trial-images.sha256
docker load -i trial-images.tar.gz
docs=../../../docs/opencode-authoring/phase0
python3 -B "$docs/isolate_opencode.py" --image "$(cat cli.id)"
python3 -B "$docs/verify_history.py" --git-dir tiny-history.git --image "$(cat base.id)"
backend=../../../backend
export PYTHONPATH="$backend:$backend/tests${PYTHONPATH:+:$PYTHONPATH}"
python3 -B -m phase0_runsc --socket "$DOCKER_HOST" --image "$(cat image.id)"
python3 -B -m phase0_runsc --socket "$DOCKER_HOST" --image "$(cat review.id)" --folder 03-review
```

两个镜像各 13 个文件全部对照通过，写入、文件哈希不一致、缺失镜像均拒绝。`runtime-linux.log`、`review-linux.log`、`history.log` 记录结果。裸仓库只需 fetch 上述修复与考试提交、深度 2、无 tags。隔离脚本以 Linux UID 1000 或有权为临时目录设置该属主的本机用户运行。

Windows 独立测试库启用 VIBEEVAL_RUN_DB_TESTS、VIBEEVAL_TEST_EXAMINER_ROOMS，执行 `python -B -m unittest discover -s tests -v`。共 721 项，704 通过、17 跳过。Linux 另建本机 PostgreSQL 19 与固定 python-debug-01 测试镜像，设置 SANDBOX_DOCKER_URL、SANDBOX_IMAGE_REF、VIBEEVAL_GVISOR_IMAGE_REF 和 VIBEEVAL_RUN_GVISOR_TESTS、VIBEEVAL_RUN_WORKSPACE_TESTS、VIBEEVAL_RUN_DB_TESTS，补测 test_snapshot_storage、test_sandbox_execution_gvisor、test_sandbox_submission_integration.GvisorSubmissionIntegrationTests、test_workspace_gvisor，共 27 + 8 项通过，包含全部 17 项。详见 `ci-final.log`、`linux-execution.log`、`linux-final.log`。

最初测试镜像遗漏工作区，在健康检查即被拒绝。补齐后把 root 所有的源码目录设为 0555，导致原子编辑和保存失败。保留两个 uid 1000 可写文件，目录改为 root 所有的 0755 后通过。未改变应用权限或测试断言。旧题基础设施通过不代表新编程题通过。

## 停机检查

本轮停机时 Docker 容器清单为空，独立守护进程退出后还留有 35 个本次临时目录下的 containerd shim。`docker-lab.log` 有对应的恢复已退出容器错误，涉及 runsc 的 resume。已逐项核实二进制路径、任务工作目录、运行时参数和无子进程，停止本轮遗留进程，并清理临时挂载和 WSL 临时目录。仍需在目标主机复测暂停、关闭、删除及后台进程回收，不能仅看容器清单。没有证据表明该现象只在 WSL 出现，也未确定它和交卷时 Docker 409 的因果关系。

本机 OpenCode、代理、浏览器试考服务、两套 PostgreSQL 和临时引擎均已停止。本轮临时服务凭据已清理。首轮 Windows 数据库和原始材料、第二轮日志、六份试考记录及实验镜像保留在 Git 忽略路径。本轮只在本地开发，没有推送分支或更改共享服务。
