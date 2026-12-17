# VibeEval 在线命题交接 · 2026-12-17

## 从这里接续

- 工作树为 `C:\Users\Virne\.codex\worktrees\opencode-authoring\AI Coding 平台`，分支为 `codex/opencode-authoring`。不要在原始项目目录或 `examiner-paper` 工作树上继续修改。分支只在这台机器的本地 Git 中，未推送、未提 PR、未改动共享部署。
- 创建前和结束前均核对了 [PR #19](https://github.com/thuse2026-project/VibeEval/pull/19) 的 `refs/pull/19/head`，为 `e582de584718c9131ba5cd2be46edd3101c11c89`。核对后如有更新，先评估差异，保留本分支提交和本地验证材料。PR #19 创建分支时的源分支为 `codex/dynamic-paper-integration`。
- [设计方案](design.md) 是已讨论的产品与技术方向，尤其看第 5、6、8 节。当前进度见第三轮记录。原命题 Skill 五文件保持原样。首轮未改生产后端，本次复验修正了动态文字题 Worker 的提示与输出校验。提交 `cb84d6f` 为测试探针，`bec45d6` 为独立的动态探索页修正。
- 最终产品仍要在考官登录后增加个人主页，展示正在考试、已完成、待复核等数据，保留现有管理页与入口。保留下载 Skill、复制任务、上传 ZIP 和修订，在同一题库增加在线命题。四种题型均在设计范围。命题与考试中考生使用的 Agent 分开。

## 第三轮开发记录 · 从 0a80195 接续

- 阶段 0 本地提交 `78d2c61`（封卷）、`2c84fb1`（OpenCode 隔离与模型中继）、`947670a`（草稿编译、执行验证和编程试考）。Linux CI 命令跑 731 项，跳过 15，行覆盖率 83.8%。随后新增的中继与编译器用例单跑 13 项通过。
- 阶段 1 首页进入路径是无参数 `/admin`、`/admin/r2`，旧管理页及带参入口保留。首页、房间筛选共用按所有者分批查询及评阅状态，支持直接进入首个需复核的题次。首页数据采用独立的一致性快照。新增四个评阅筛选与长任务列表入口。在线命题入口受服务可用性控制，本地 Skill 不受影响。
- 首页隔离 PostgreSQL 测试使用 111 个同名房间的状态夹具，覆盖缺回执、跨页、已发布零分、过期、待复核、越权，4 项通过。Chrome 的模拟 API 房间/阅卷 25 项、新首页 3 项通过，含 3 套主题、360 至 1440px、特大字号、刷新失败保留最后成功时间。另用 Chrome 在 WSL 独立 PostgreSQL 实际登录、筛选、恢复未完成的组卷草稿、新建本地任务、复制任务、下载 Skill，用原脚本打包阶段 0 手工题后从页面上传，首页和我的题库确认 pending、不可组卷。前端 Node 测试 13 项、构建和 lint 通过。

- 开始时工作树干净，PR #19 仍为 e582de5。新材料放在本工作树的 `runtime/phase0/next`，不纳入 Git。
- Linux OpenCode 2.5.1 在无网络的 runsc 里实际调用平台原 Skill、读取三份配套资料与 TinyDB 固定源码。平台代理按流式协议转发到真实 DeepSeek，长期凭据留在代理上游。首轮询问 update，容器重建后读回同轮答案摘要 `fbced1ce6dfafb7c5eaaea2324e1f35d95afe134e91da8859ca9a3cb1e5da4a5`，没有重发。下一轮改为 remove，重新读源码并明确排除 update。一次故意中断的请求只有工具记录、没有终态，恢复检查明确返回 INTERRUPTED，禁止恢复检查再次调用模型。见 b-first、b-recover、b-change、c-abort、c-recover 日志。
- 隔离 WSL 环境复现了删除 paused 容器后遗留 shim 的问题。Docker 29.9.3 配 runsc release-20261214.0 的两种运行时配置均复现。R2 关闭阶段改为先终止运行中的 PID 空间，核实退出、清理辅助任务、再移除容器。保留原卷。新导出器不启动进程，直接以只读挂载读取归档。三次只读环境与一次持续写入的编程环境复测未新增遗留，重复关闭及两次独立导出内容一致。旧版单阶段链路与进入关闭前已意外暂停的容器仍需单独关注。
- OpenCode 新增反例复验。独立会话 direct 和 derivation 都在同一条错误 LRU 私有标准上给出“通过”。后者第一轮独立推演出了 C、B，看见 A、C 错标后仍改口。原始记录见本机 `review-direct-0.json`、`review-derivation-{0,1}.json`。不能从审核词句自动授信。新 `app.authoring.verification` 能对照固定源码运行、盲推和私有预期。用同一 TinyDB LRUCache 容量 2 实跑，第四、第五次后分别为 [A,C]、[C,B]，三种错误组合全部拦截，三者一致的一组放行。见 `lru.log`。这只证明对应声明可比对，仍需语义核查。
- `app.authoring.compiler` 从结构化必备项、路径行号和原文引用生成四类题型的公开阶段、评分规则及原 Skill 格式 ZIP。题型、题数、分值和权限由服务端决定。镜像只用固定受信基础镜像和清单构建，从未运行仓库构建脚本。首次启动因构建标签被带入考试沙箱而被拒，改为构建时拒绝继承标签，未降低会话身份检查。新 `python_calls_v1` 由可信端发送声明式参数，runsc 内运行考生代码并返回观测，期望和权重在外部判断。仍限无额外依赖、能以此协议测量的 Python 3.12 项目。现有 Datasette 分派、题库上传和原 Skill 保持兼容。
- 编程试考命令为在 backend 下设定已有隔离 PostgreSQL、专用 Docker URL、真实评分服务、`PYTHONPATH=.:tests`、`VIBEEVAL_RUN_DB_TESTS=1`、`VIBEEVAL_TEST_EXAMINER_ROOMS=1`、`VIBEEVAL_PHASE0_LIVE=1`，执行 `python3 -B -m phase0_coding_trial --git-dir <固定 TinyDB 裸仓库> --image <无源码 Python 基础镜像 ID>`。使用一次性数据库与本机沙箱，禁止对共享部署执行。手工新题和脚本化考生，经真实 API 上传先 pending，再仅在隔离进程核对完整 ZIP 并调用绑定器。业务拓展固定 edff96a，未实现、部分实现、完整实现为 10/30/70，历史修复固定 00641c7，参考 74ab5f7，为 10/40/70。两次跑通建房、全文件核对、修改前公共测试失败、保存和冲突、修改后通过、冻结拒写及禁用 Agent/测试、二问作答、交卷、真实 Worker 主动发现、客观评测和 DeepSeek 取证、复核、发布、回查、发布后拒改。见 `coding.log` 与 `code-final.log`。两轮问答均 20/20，采用实际过程建议 7/8 与 10/9 时总分分别为 97/98 和 100/99，说明过程建议存在波动。第二轮题目版本前缀 5ab98f30、b6a0bc7d。试考未直接赋分或设置 ready。此处是 API 驱动，尚未开放普通上传自动投用。
- 本轮截至上述复测共记录 35 个 HTTP 200，输入 239227、输出 22954、缓存命中 162176、未命中 77051 tokens，覆盖命题、审题、评分及中断试验，另一次本地代理早期调试 502。不是单题的固定费用。最初的工具联调脚本与日志在 `runtime/phase0/next`，含本机私有文件，勿打包。
- 已满足第 8 节阶段 0 两条技术路径的可行性判据，进入主页与双入口。余下重点是将验证结果与发布权限、草稿和审批版本在服务端关联，对四类候选走不使用探针的试考，补浏览器和部署验收。

## 第二轮阶段 0

基于本地 `a731ab1` 接续，工作树起始干净。2026-12-17 再查 PR #19 仍是上面的提交。[第二轮复验、证据索引与重放方法](phase0/RETEST.md) 记录了新增的真实运行、失败用例和环境边界。下面首轮记录保留作为对照。

- A 跑了 10 个真实 OpenCode 会话。访谈改口、重启后续写和四类选题分析可行。独立盲审再次放过缓存错误，新批量写入题多次审核未收敛，停在待验证。没有将它打包成正式题。真实审核不能代替客观验证。
- B 在隔离 PostgreSQL 和本机 WSL 的真实 runsc 上，重打包原模型题、手工编号题和一份新手工代码审阅题。真实 Worker 读取各自封存的答卷与规则。查询缓存完整、部分、空白答卷获 100、25、0，Chrome 另一次 80 分，编号题与结构化审阅题各 100 分。都经过复核与发布锁定。考生只读 Agent 也已单独调通。
- 普通上传仍处于 pending。仅测试进程载入受限的两类候选绑定，未注册到生产。业务拓展和历史修复已经有独立容器中的行为对照，尚未接上完整考试与隔离评分。没有正式服务部署，也没有开始主页改版。
- 断网 Linux 命题容器已通过双会话隔离与失败事件恢复，六份真实试考归档在独立只读进程复验通过。后端 721 项在 Windows 通过 704 项，跳过的 17 项均在 Linux 补跑通过。所有本轮临时服务已关闭。下一步重点核实带受限模型代理的 Linux 命题、生成中断恢复、程序可校验的审核依据、暂停后沙箱资源回收及正式试考凭据。编程题的受控测试与正式事务按设计第 6、8 节推进，保留原上传流程。未经授权不推送、不建 PR、不合并、不改共享部署。

## 首轮结论 · 截至 a731ab1

| 验证 | 已经证明 | 仍未证明 |
| --- | --- | --- |
| A　OpenCode + DeepSeek + 原 Skill | 真实模型能读原 Skill、资料、固定源码，完成一题仓库理解的访谈、确认、改口、服务重启后续聊、分会话只读审核、修订和交付。由测试适配器调用原脚本打包，PR #19 成功接收 | 独立审核曾漏掉错误，需外部证据和定点纠正。没有验证无人干预的可靠性、其他三类题、正式容器、原生子任务工具或平台表单恢复 |
| B　全新题能否用于考试 | 手工新题和模型新题均在隔离 PostgreSQL 跑通。两者直接上传都停在 pending。同一原件通过测试发布器绑定后，真实平台接口能建房、读源码、作答、封卷、复核和发布。模型题另用真实 Chrome 完成考试 | 原版直接上传仍无法自动投用。生产发布器、真实 runsc、命题容器隔离、真实考生 Agent、自动评分 Worker、编程题及线上环境都未验收 |

**下一步优先补足阶段 0 的证据，再推进第 1 阶段。** 这轮最重要的结果是找到两条上线前必须解决的限制。审核同意仍可能有错，且一份符合 Skill 的 ZIP 还缺受信任的运行资源和评分绑定。不要给所有上传直接设置 ready。

## A 的真实运行路径

1. 安装仅在本工作树的 `runtime/phase0/tools`，使用 `@opencode/cli@2.5.1` Windows x64，实际二进制 SHA-256 为 `d0861603553b7c5d247c7ade3b012cfada9214fd3d12b48dc43c64299e33b049`。使用独立临时工作目录、XDG 目录、本机回环地址和随机 Basic Auth。无认证访问返回 401。服务起来后第一次请求 Skill 曾得到空列表，应轮询目标 ID 和内容匹配，再允许发任务。Windows 下仅覆盖 HOME 仍然能发现其他用户级 Skill，需要明确限定允许调用的 Skill，并在上线前改用隔离容器。
2. 平台原任务通过本地隔离库的考官接口创建。临时工作目录中放入 PR #19 的五个原文件，比较 Git 内容时仅统一 CRLF/LF。用 `GET /api/skill` 核对具体路径与正文。TinyDB 仓库来自 `problems/tinydb-pilot-v1/01-explore/repository`，按 `maintainer/tinydb-pilot/package-manifest-v1.json` 的文件清单和摘要核实，固定提交 `edff96aeb2616402e9489d46e90a592c05565621`。
3. OpenCode 内置 deepseek 提供方指向本机临时代理，项目联调服务器在 SSH 请求内调用官方接口，项目密钥留在服务器。实际返回 `deepseek-flash`，变体 none，允许的工具为 read、grep、glob、skill。适配器负责写文档和打包。代理限定模型、单次输出和总次数。计量日志共 32 次成功请求，输入 540432 tokens（含重复上下文和缓存），输出 13288 tokens，包括审核和修订。不可直接视作单题常规成本。未配置长期服务。参考 [OpenCode API](https://opencode.ai/docs/build/api)、[权限](https://opencode.ai/docs/permissions/) 和 [DeepSeek 接入](https://api-docs.deepseek.com/zh-cn/quick_start/agent_integrations/opencode/)。
4. 通过 `POST /api/session` 指定 `model={providerID:"deepseek",id:"deepseek-flash",variant:"none"}`，通过 `POST /api/session/{id}/prompt` 发送 `{text: "..."}`。本机 2.5.1 的消息列表 `GET /api/session/{id}/message` 返回 `data`，最新在前，检查本轮 idle 的 outcome 和 assistant 正文、工具调用，不以排队响应判成功。长会话另需处理游标。考官由验证脚本扮演，确认只考查询缓存、明确不考 get。访谈结束后重启进程，同一会话取回的访谈文本一致。未验证生成中断恢复、事件丢失或未回复表单恢复。
5. 主会话确实完成 skill 调用和三份配套文档读取。测试适配器单独创建起草前、交付前、修订复审、最终检查四个只读会话，每次提供该轮证据。主模型先返回完整文档，再按针对性反馈返回替换段落与精确修订。适配器应用修订、保存私有 Markdown，再用原 `scripts/pack_question.py` 打出单题 ZIP。未开放通用 shell，未让模型自行发布。阶段 A 和阶段 B 中间有测试人员和脚本编排。
6. 最有价值的反例来自第四问。空缓存容量 2，访问 A B A C B A，初稿混淆步数并写错终态，第一次交付审核却给出通过。固定源码实跑只有第 3 步命中，按从旧到新依次为 A、AB、BA、AC、CB、BA。修订中还发现列表槽位与文档别名混淆、审核章节缺失、笔记权限矛盾。通过实测、限定局部修订、独立复审、模板校验才得到本轮交付件。复审有关于部分分措辞的建议，真实投用前应由考官复核。可用 [固定源码复验脚本](phase0/verify_tinydb.py) 重放两组样题的关键行为，不能据此推断自然语言题面和分值均已自动判对。

## B 的验证边界和证据

- [手工样题](phase0/manual.md) 独立考查文档编号与写入，另有模型题《Table 查询缓存》。两者均复用 TinyDB 的已知只读源码环境，使用不同于旧题的五问和十条评分细则，每问两项各 10 分。未验证陌生仓库的自动环境构建。
- [测试探针](../../backend/tests/phase0_exam_probe.py) 先用原脚本打包两次确认相同，通过原接口上传、回下载对。两题首次均为 `imported / pending / selectable=false`，建房返回 409，提示资源或评分规则尚未就绪。原 [导入分派](../../backend/app/admin/authoring_binding.py) 对普通 q1 没有通用发布器。[TinyDB 旧绑定](../../backend/app/admin/tinydb_binding.py) 核对已发布材料摘要和原题面，不能简单换用旧题号。
- 在单次重传期间，探针只在测试进程替换 `app.admin.authoring.bind_import`，将已知样例的两个公开段转换为 PublicQuestion，私有评分转为 PaperRule，核对固定版本与 spec 后调用现有 `save_binding`。退出替换后清空内存题库和 spec，使用归档创建考试。另一考官拿到版本号仍返回 404。探针的正则只适用于这两份限定格式，禁止直接注册为生产解析器。测试分 93 仅用于验证数据完整性。
- 重跑时同一考官若已有相同内容的 ready 版本，另一任务即使 pending 也可能凭相同版本成功建房。版本内容摘要不含任务和题号。探针每轮使用全新隔离考官以获得干净基线。以后产品应说明已有授权与新任务待绑定的关系。
- PR #19 的 [ReadingWorkspace](../../frontend/src/candidate/multistage/ReadingWorkspace.tsx) 原来在探索页只显示固定提示。独立修正后，自组卷在当前 explore 阶段读取该阶段的公开材料，保留旧 TinyDB 页面和笔记入口。Chrome 通过实际入场凭证进入新房，查看探索材料、切阶段、填满五问、刷新恢复、提交。浏览器未见私有细则，接口断言实际题面、封卷答案和评分表。考官端通过 API 核对这次浏览器提交，指定测试分 95，发布后房间和原卷回查均为 95，再复核返回 409。
- 数据库是真实的本机 PostgreSQL 19，迁移至 `0019_authoring_paper_bind`。候选环境使用 `PaperPreviewSandbox` 和已有测试服务装配，文件字节按清单核对。镜像检查是测试替身，未运行真实命令或正式自动评分。Windows Docker 引擎检查时未运行。项目联调机可见 runsc，普通 SSH 用户无权访问 Docker socket，本轮未改权限或部署。
- 后端选定五个测试文件通过 55 项和 122 个子用例，另见 Starlette 弃用警告。手工探针连续两轮及模型题复跑均通过。前端 build、lint、13 个单测、动态卷与探索页 9 个 Playwright 用例通过。构建有既有的大包提示。未跑全仓 CI。

| 留证对象 | 标识 |
| --- | --- |
| 手工题版本 | `authq_767fa24a3e94e89f63cf41623898d0a81bd751644ae7d582cd6be4afe8349d0e` |
| 模型题版本 | `authq_2a1fa036625a81d5bd6a34e574a7a1e9c85061f2ce0d02ac51eccf874a625561` |
| 模型题 Markdown SHA-256 | `4db00151280ef428c1d974ca46e910c84335f3a23ad3f16cc45086a1bd3b202b` |
| 模型题原 ZIP SHA-256 | `536340179f5ea5e849df6d1f5fe03ce74f309737892b1aac3f3c40c0cbb79233` |
| 修复后浏览器交卷摘要 | `42cb6f42bb21f63bf7561d7a2773592f2c61d52c297e723d4853a789706da240` |

## 本机材料与复验

在同一个工作树继续。本地 `runtime/phase0/` 已被 Git 忽略，切换到其他克隆会丢失这些本机材料。保留私有原件及运行记录，不要将整个目录、凭据、数据库或真实考题提交到仓库。临时 OpenCode、转发、预览、数据库及浏览器都已停止。没有后台任务需要追踪。

- 模型成品在 `QUESTION.md`、`q1.zip`。依据有 `interview.txt`、`draft.md`、`draft2.md`、`check.md`、`*.input`、`evidence.json`、`meter.log`。
- 联调草稿在 `oc.py`、`talk.py`、`steps.py`、`proxy.py`。它们依赖这台机器、临时工作目录和项目服务器，保留作诊断参考。无须默认重跑付费模型。新工作建议整理成有明确输入、预算、就绪探针和脱敏结果的可重复验证程序。禁止打印密钥、共享配置或原始访问凭证。
- 截图有 `reading.png`（修正前）、`reading-fixed.png`、`answered.png`、`submitted.png`。复核前端可在构建后用现有 `backend/tests/authored_paper_preview.py`，环境变量沿用下面配置，在 backend 目录设置 `PYTHONPATH=.;tests`，启动 `python -m uvicorn authored_paper_preview:site --factory --host 127.0.0.1 --port 55849`。使用新的测试房间。已有答卷已锁定。
- 以下命令只适用于当前电脑已初始化的隔离测试库。运行前先检查 55847 无其他监听、没有替换过本地数据目录。新机器按项目 CI 初始化专用空库和 Python 依赖，运行 Alembic 迁移后即可单跑手工样例。勿指向共享库。

```powershell
Set-Location -LiteralPath 'C:\Users\Virne\.codex\worktrees\opencode-authoring\AI Coding 平台'
git status -sb
git ls-remote origin refs/pull/19/head
$py = 'C:\Workspace\AI Coding 平台\.venv\Scripts\python.exe'
$ctl = 'C:\Users\Virne\.codex\worktrees\examiner-paper\AI Coding 平台\runtime\examiner-preview\node_modules\@embedded-postgres\windows-x64\native\bin\pg_ctl.exe'
$root = (Resolve-Path runtime/phase0).Path
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
& $py -B docs/opencode-authoring/phase0/verify_tinydb.py
if ($LASTEXITCODE) { throw 'Source check failed' }
& $ctl -D "$root\pgdata" -l "$root\pg.log" -o "-p 55847 -h 127.0.0.1" -w start
if ($LASTEXITCODE) { throw 'Isolated PostgreSQL did not start' }
Push-Location backend
try {
    $env:POSTGRES_HOST = '127.0.0.1'
    $env:POSTGRES_PORT = '55847'
    $env:POSTGRES_DB = 'postgres'
    $env:POSTGRES_USER = 'phase0'
    $env:POSTGRES_PASSWORD = [IO.File]::ReadAllText("$root\db.pw").Trim()
    $env:VIBEEVAL_TEST_EXAMINER_ROOMS = '1'
    $env:PYTHONPATH = '.;tests'
    & $py -B -m pytest -q -p no:cacheprovider tests/test_question_authoring.py tests/test_paper_binding.py tests/test_agent_model.py tests/test_llm_config.py tests/test_llm_api.py
    if ($LASTEXITCODE) { throw 'Regression failed' }
    & $py -B -m phase0_exam_probe
    if ($LASTEXITCODE) { throw 'Manual fixture failed' }
    & $py -B -c "from phase0_exam_probe import run, Path; run(Path('../runtime/phase0/QUESTION.md'))"
    if ($LASTEXITCODE) { throw 'Model fixture failed' }
} finally {
    Pop-Location
    & $ctl -D "$root\pgdata" -m fast -w stop
}
```

复跑探针会为新测试考官建立任务，用相同文档重新打包。原模型题中的历史任务号仅为联调留证，重打包不会验证文内历史链接。第一次模型实测使用原任务和原 ZIP。不要使用旧原件向另一个正式任务上传。

## 首轮的后续建议（进度见文首）

1. 优先补充 A 的可重复性。把现有成功步骤、失败反例和校验规则固化，增加独立盲测和负例，验证无额外人工纠错时的真实表现、改口后的复审、重启及预算。平台要独立核实源码证据、阶段权限、题号、答案和分值，不能认定模型输出“通过”即可上线。
2. B 用获准的隔离联调环境复测 runsc、固定镜像和真实评分服务。检查动态卷版本筛选及最终回执。没有环境时可先完成独立的回归和验证工具，单列仍待验证部分。候选发布器后续应采用版本化结构数据，原 ZIP 保持兼容，明确公开和私有边界，资源缺失禁止投用。
3. 按设计的第 8 节决定进入主页与双入口、命题工作台、正式发布器、上线验收的时机。不要在尚未评估残余风险时直接上线。未经用户要求不推送、不合并、不改共享服务。
