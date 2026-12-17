# VibeEval 在线命题交接 · 2026-12-17

## 从这里接续

- 工作树为 `C:\Users\Virne\.codex\worktrees\opencode-authoring\AI Coding 平台`，分支为 `codex/opencode-authoring`。不要在原始项目目录或 `examiner-paper` 工作树上继续修改。分支只在这台机器的本地 Git 中，未推送、未提 PR、未改动共享部署。
- 创建前和结束前均核对了 [PR #19](https://github.com/thuse2026-project/VibeEval/pull/19) 的 `refs/pull/19/head`，为 `e582de584718c9131ba5cd2be46edd3101c11c89`。核对后如有更新，先评估差异，保留本分支提交和本地验证材料。PR #19 创建分支时的源分支为 `codex/dynamic-paper-integration`。
- [设计方案](design.md) 是已讨论的产品与技术方向，尤其看第 5、6、8 节。当前进度见第三轮记录。原命题 Skill 五文件保持原样。首轮未改生产后端，本次复验修正了动态文字题 Worker 的提示与输出校验。提交 `cb84d6f` 为测试探针，`bec45d6` 为独立的动态探索页修正。
- 考官首页已落地。保留下载 Skill、复制任务、上传 ZIP 和修订。命题与考试中考生使用的 Agent 分开。所有“考官确认”实测均为本机隔离测试身份操作。

## 验证先停，确认后自动修订和复验 · 从 af82a5f 接续

- 2026-12-17 考官确认交互方式。普通验证失败后停在原稿。考官可以修改要求，也可以保留原要求，选定范围后点击一次开始修订和复验。考官正在考虑更换需求，已明确暂时不跑 OrderedSet 原题和副本。本轮未触发其任务，未调用模型，未代为确认、试考或发布。
- 新接口只接受已有验证反馈的修订请求显式携带 `auto_repair: true`。普通验证、旧请求、方案调整不会预先授权。留空沿用原要求，填写新要求后优先按最新考官决定处理。若仅一问与实测冲突，页面默认选择该问。调整题型或源码仍应走调整方案或范围，再由考官确认。
- 每次授权最多 3 轮，首轮计入。每次自动交接都在同一任务锁和同一事务内结束上一作业、创建下一作业，使用既有队列、预算、租约和恢复机制。自动生成的版本保留历史，不会伪造新的考官决定。选择单问后，后续自动修订不能扩大范围。操作“暂停”即使遇上作业交接也只作用于同一次授权。
- 仅独立推演有误时重新盲核和实测，保留原稿。复验通过停在待确认发布，需要考官决定、超出授权范围、达到轮数上限、运行中断或预算不足均停止。自动流程不包含试考、入库或建房。现有本机网页 API 和 Worker 没有重启，以免打断考官编辑或丢失登录状态。下一次启用时须协同加载新 Worker 和 API，先确认队列空闲。旧 API 未返回 `repair_limit` 时网页保留手工操作。
- 临时 PostgreSQL 按 CI 开启数据库及考官集成测试，后端 767 项中 752 项通过、15 项跳过。所改 Python 文件经 Black 和 Ruff 检查。命题流程用合成题，模型回复与沙箱观测为测试替身。验证通过路径使用实际编译和原 Skill 打包，未产生真实发布。前端 lint、构建、13 项单元测试和 57 项模拟接口浏览器回归通过。独立 Chrome 里核对了空要求、填写新要求、默认修订范围及冲突保留输入。见本机忽略目录 `output/playwright/auto-review/` 的 `consent.png`、`revised.png`、`configured-regression.log`。本轮不据此判断真实模型能否自行收敛。

## 处理反复验证分歧 · 从 258d915 接续

- 2026-12-17 只读核对本机 OrderedSet 命题记录。第 9 版两次、第 13、15、17 版各一次均在行为核验出现分歧。第 4 问的参考结论、评分和检查预期与固定源码不一致，第 5 问的预期与实测一致，独立推演出错。第 18 版只保存了考官决定。该次命题请求体达到 531,763 字节，超过本机调试中继的 500,000 字节上限，未计入中继请求，页面仅报 MODEL_UNAVAILABLE。这里的请求体长度不能当成模型实耗 tokens。
- 追查时在任务所属库对照 `authoring_revisions`、`authoring_runs`、排队事件及本机中继的用量计数。命题日志本身没有足够信息。不要输出密钥、完整提示、会话、检查点或个人草稿。本轮未在体验者任务上代为修订、验证、试考或发布，也没有新增模型调用。
- 文字题核验按检查编号、调用摘要及数据类型区分草稿错误和独立推演错误。只给考官和修订 Agent 提供对应小问、输出序号和安全摘要，不把核验 Agent 的错误猜测当作修订目标。独立推演仍只看匿名调用和固定源码。单问修订可由 Agent 明确提交 `use_observed: true`，同时提交完整参考答案、评分项和试考作答或审阅发现。只有原调用的短小、安全实测结果可供采纳。重复已证伪的相同调用预期或移除有分歧的检查会触发原有有限修复流程。改动调用时还要重新实测。
- 在同一任务、题号、受测修订和摘要下追溯仅追加考官决定的失败重试，复核草稿和源码范围相同后再使用历史观测。修订开新模型会话，保留命题目标、已确认方案、最近对话和原草稿。新稿没有验证凭据，仍须重新通过实测、独立核验、交付复审和考官确认。没有为特定题目设置例外，未改动原 Skill、ZIP 及评分路径。
- 用原选定的源码与原 runsc 环境重放第 17 版 4 条检查，与历史记录逐项一致。第 13、15、17 版相同错误均被新修订检查拒绝。在内存副本仅修订第 4 问，沿用全部操作，4 条预期与重跑结果均相同。旧独立预测仍被拒绝。此为人工构造修订和真实执行验证，未验证新一轮 DeepSeek 自动收敛，未写入体验者任务。
- 本机队列空闲时仅替换独立命题 Worker，父服务退出时守护进程会结束本次 Worker。核对 `demo-author.pid` 和 `demo-author-next.log`。原网页 API 在进程内保存登录，保持运行。当前中断的修订可从“修订范围”选小问，不填文字，点“继续修订第 N 问”。填写文字则使用“按要求修订”。下次正常重启 API 后，详情可返回 `validation_issues`，对仅一问需要修订的情况显示“按实测修订第 N 问”，只涉及独立推演时显示“重新独立核验”。调试中继的计时和预算未改，预计本次最晚于北京时间 23:47 停止提供模型请求，先核对实际进程与用量再继续。
- 后端在独立临时 PostgreSQL 迁移至 0020，按 CI 启用 `VIBEEVAL_RUN_DB_TESTS=1` 与 `VIBEEVAL_TEST_EXAMINER_ROOMS=1`，运行 `python -m unittest discover -s tests` 共 760 项，745 项通过，15 项跳过。另测了模拟推演和观测经过实际验证拒绝、修订中断、重试、拒绝相同错误、定向修订及凭据失效的完整链路。临时库已清理。变更的 Python 文件通过 Black 和 Ruff。
- 前端 lint、13 项单测、配置在线入口的构建和 57 项模拟接口浏览器回归通过，保留原有构建大分包提示。独立 Chrome 会话模拟中断后选定小问、按实测修订和独立核验，未接入真实写接口。截图和日志在本机忽略目录 `output/playwright/authoring-repair/` 的 `resume.png`、`issues.png`、`blind.png` 与 `configured-regression.log`。

## 在线命题的长文本输入 · 从 9b47f88 接续

- 2026-12-17 根据考官体验反馈，新建、补齐和调整范围共用的“考查目标与边界”移到题型和快照前面，独占一行。需求和回复按内容增高，并显示已用字符数。达到高度上限可在框内滚动，不支持 `field-sizing:content` 的浏览器仍可手动调高。
- 桌面端从左到右为任务、材料、对话。对话占双栏区域约 59%，回复和修订操作放在对话滚动区下方。原目标和历史可展开，等待确认时默认展开 Agent 建议，失败时优先显示修订反馈。宽度不超过 860 CSS 像素时对话在材料前。仅调整考官前端，保持提交条件、接口、试考、原 Skill 和 ZIP 路径不变。
- 在本机独立 Chrome 会话读取已有 OrderedSet 题目，检查已有快照、文件预检、调整范围、历史展开、五个材料页签及多行回复。未提交用户的修改、触发模型或改变任务。初次添加题目的空任务外壳由浏览器拦截模拟。1440 × 950、标准字号下，同一段 391 字符的需求从 518 × 128 变为 1100 × 485，框内纵向溢出从 347 像素降到 0。实际回复区宽 574 像素，输入七行后高 205 像素。
- 单独使用模拟数据检查待确认、需要修订、草稿、窄屏和石墨深色大字。320 至 1707 宽未见页面横向溢出，1366 × 768 和 1280 × 720 标准字号可看到操作区。特大字和小屏允许页面上下滚动。模拟仅修订第 4 问返回 409 时，原文和选项仍保留。截图、脚本与日志在本地忽略目录 `output/playwright/authoring-input/`，见 `before-goal.png`、`actual-goal.png`、`actual-reply.png`、`verify-1366.png`。
- 前端 lint、13 项单元测试和构建通过，仍有工作区大分包提示。独立构建遗漏 `VITE_QUESTION_AUTHORING_PATH` 时 3 项入口测试失败。按部署设置 `VITE_QUESTION_AUTHORING_PATH=/admin/r2/authoring` 后重新构建，隔离预览中 56 项模拟接口回归全部通过，见 `configured-regression.log`。本轮未进行新题发布或共享环境验收。

## 本地体验与考官界面调整 · 从 870c49b 接续

- 本轮重新启动了本机隔离环境供考官体验。Vite 监听 127.0.0.1:55859，后端、模型中继、隔离 PostgreSQL 分别使用 55858、55856、55853。WSL 专用 Docker 保留 runsc。主库 lab_web，试考库 lab_trial。命题与评分 Worker、到期检查均在本机运行。重启前先核对服务、进程归属及在途任务。第三轮收尾时的停机状态已变更。
- 启动后用极小请求核对 DeepSeek HTTP 200，隔离运行 python 得到 3.12.3。体验账号各自只能访问自己的私题。中继沿用本次联调的累计额度及 10000 秒时限，预计北京时间 23:47 停止。浏览器会话也有独立有效期。临时启动与检查工具仅保存在忽略目录 runtime/phase0/next，不随代码分发。新开的体验窗口使用 Chrome 浏览器沙箱，已核对主进程无禁用沙箱参数。
- 根据考官反馈，首页统计合并展示，双列用 CSS subgrid 按行共享高度，空状态居中。首次在线命题不显示空任务栏，保存后恢复题目导航和用量。题型、源码来源、材料及对话采用单选行、标签和分栏。同步精简本地上传、题库、考试房间、组卷、答卷及复核页面的次要按钮和边框。未改动后端、考试规则、原命题 Skill 或考生界面。
- 真实 Chrome 核对考官首页、空白任务、已有多题任务、快照选择与预检、考生预览、题库、组卷草稿、既有答卷及复核。首页一场考试、四个任务时，1440 CSS 像素宽下两列底边差从 313.77 像素降至 0。深色大字模式抽查 320 至 1440 宽度。保留 demo-ready.png、demo-studio-updated.png、two-*.png、large-*.png 等本机截图。未用体验者账号提交新命题或创建新考试。前端 lint、构建及 13 项单测通过，构建仍有既有大分包提示。56 项模拟接口的 Playwright 回归通过，含新增的动态行对齐和保存首题后继续添加题目两项，记录见 flat-integration.log。

## 第三轮开发记录 · 从 0a80195 接续

### 本轮交付与已知边界

- 本轮在本地完成阶段 1 至 3 的主流程和阶段 4 的隔离联调。阶段 4 尚无共享预部署或正式环境验收。PR #19 的远端 head 在收尾复查仍为 `e582de584718c9131ba5cd2be46edd3101c11c89`。未修改原项目及其他工作树，未推送、开 PR 或修改共享部署。
- 本地提交 `cc974ee` 处理审阅题完整段落和 Python 双下划线标识符，`7f05145` 加入数据库、Agent、审核与验证，`8d7a400` 对接试考、发布及题库，`7dc0479` 为网页工作台和冻结记录展示，`dbf23f8` 将独立 Worker 依赖加入镜像白名单并仅为源码及草稿调整代理上限。原命题 Skill 五个文件未改。
- 真实 Chrome 的混合试卷从考官首页开始，限制同仓时拒绝跨仓，改为允许跨仓后刷新核对题序并建房。另一浏览器使用入场凭证，四个题次均提交取得独立回执。第一题为会议室排期，读 schedule.py，填写具体边界案例的五个报告字段，刷新逐字核对。第二题为库存，原版公开测试因缺少新增函数失败。考生采用余额递减算法，首次逐字模拟输入导致编辑器自动缩进，换成粘贴后校对保存的全部字节，公开测试通过。终端另查缺口、空需求、同对象扣减、负数与正数抵消。第三题在旧版 TinyDB 复现失败批量写入导致自动编号 2 而非 1。考生在两处写入失败分支恢复先前计数并重新抛出异常。公开测试转绿，另在真实 JSONStorage 检查非 Mapping、单条及批量序列化失败、数据保留、混合显式编号和重复编号，得到 CHECKED 4 11。两道编程题均实际冻结，确认新问答出现且终端、Agent、运行测试均撤销，保存两问并刷新逐字核对。第四题复用第一题同版本，打开时无旧报告，选择未发现问题作为对照，刷新仍保留，提交整卷并重载。
- 真实 Worker 对本场执行 sweep，处理前 4，处理后 0。考官 Chrome 核对第 1、4 题版本相同、答卷和建议不同，分项合计为 100 和 0。第 2、3 题版本各自独立，客观均 70、问答均 20，经页面发起过程建议 10 和 9。逐题复核并保存理由后，整场 299/400，刷新回查锁定，四个题次依次为 100、100、99、0，首页待办清零。独立的仓库理解题考试 98 分见下。证据在本机 `runtime/phase0/next/` 下的 mix-compose、mix-1-saved、mix-2-negative、mix-2-solution2、mix-2-terminal、mix-3-baseline、mix-3-frozen、mix-4-clean、mix-4-none、mix-4-final、mix-published、mix-done 等 PNG。不要上传该目录或私有回执。
- 后端隔离 PostgreSQL 最新回归 `ci-delivery.log` 758 项，743 通过，15 跳过，行覆盖率 80.8%。前端 `frontend-delivery.log` 中 lint、13 项 Node 测试和 build 通过，仍有既有 workspace 分包体积警告。`r2delivery.log` 的 39 项 Playwright 模拟 API 回归全部通过。真实联调用的是本机 Chrome、WSL、PostgreSQL、runsc、OpenCode 2.5.1 和实际 DeepSeek，测试账号由本机生成。曾遇到终端断开 1006，补齐 requirements-gvisor.txt 中的 websockets 15.0.1 并严格登记本机来源后，同一会话恢复。网页、Vite、模型中继、隔离 PG 与专用 Docker 均已停止，核实归属后清理了早期运行时复现遗留的 8 个无子进程 shim。保留本机忽略的证据和独立实验数据，未清空其他环境。
- 本轮模型中继 `usage.jsonl` 共 299 个请求，298 个成功响应，另有调试期间的 502。成功响应合计输入 5427279 tokens（命中 4390784，未命中 1036495），输出 196945。起始时间均在北京时间 18:03 至 20:51，按核对时的 [Flash 官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 估算合计约人民币 1.91 元，涵盖全部调试、命题、审核、验证和评分，实际结算以项目服务账单为准。

### 运行与回滚提示

1. 在目标隔离环境从仓库根目录制作应用，保留原 Skill 目录。进入 backend，装 requirements.txt 与 requirements-gvisor.txt。主库与专用试考库分别执行 `python -m alembic upgrade head` 至 0020，连接必须实际落在不同数据库。应用沿用 R2 考试服务与管理账号、入场密钥、存储和评分配置。既有完整 R2 环境可用 `python -m uvicorn examples.datasette_exam:create_app --factory` 并保留原上下文、镜像、后台维护进程和 `python -m examples.r2_marking_worker`。仓库默认 app.main 启动项本身不具备整套 R2 资源。调试环境独立装配 build_stage_app，未改共享服务入口。
2. API 与专用命题 Worker 分别配置 `VIBEEVAL_ONLINE_AUTHORING=1`。分题型开放 `VIBEEVAL_AUTHORING_TEXT_RELEASE=1` 和 `VIBEEVAL_AUTHORING_CODE_RELEASE=1`。Worker 通过 `python -m examples.authoring_worker` 启动，可带 --once。仅在服务端配置 `VIBEEVAL_AUTHORING_LLM_BASE_URL` 和 `VIBEEVAL_AUTHORING_LLM_API_KEY`，命题调用 deepseek-flash，评分和考生使用各自的 LLM 设置。另需设置 `VIBEEVAL_AUTHORING_TRIAL_DB` 或 `VIBEEVAL_AUTHORING_TRIAL_DATABASE_URL`，按需单独挂载 `VIBEEVAL_AUTHORING_TRIAL_SNAPSHOTS`。关在线开关可保留原草稿、下载及本地路径，已绑定历史卷仍要保留数据库、镜像和评分资源。
3. 需要经验证的 OpenCode 2.5.1 和无源码 Python 3.12 受信镜像，`VIBEEVAL_AUTHORING_CLI_IMAGE`、`VIBEEVAL_AUTHORING_BASE_IMAGE` 使用 sha256 镜像 ID，`VIBEEVAL_AUTHORING_DOCKER_URL` 可与考试 `SANDBOX_DOCKER_URL` 分开。设置稳定的 `SANDBOX_BACKEND_REF`，`SANDBOX_TERMINAL_ORIGINS` 严格匹配网页来源。前端构建参数为 `VITE_QUESTION_AUTHORING_PATH=/admin/r2/authoring`。本次只在隔离机器实际跑了上述程序，两个 Worker 入口可加载，Nginx 用临时目录和独立二进制通过 -t，未在共享环境构建、启动或验收整套 Compose。
4. 已实证的自动发布限只读题及无需外部依赖的 Python 函数/方法调用模板，未验证第三方服务、其他语言可执行测试、私有 GitHub 授权实机与生产容量。Agent 会漏项或错审，必须保留独立审核、可执行对照、考官确认和正式试考。静态题没有运行实证时明确提示。网站功能开关应按环境完成资源核对后再开启。上线前需验证镜像持久化与恢复、认证及反代、真实多用户负载和运行资源回收。

### 四种题型均获本地实证

- 代码审阅的匿名预测之前，独立核验一次漏掉未预订的房间，一次预测全是异常。两次均被实测拦截。改用匿名编号，逐个要求定位代码和给出可验证的行为依据。5 项独立预判与 runsc 执行一致，通过交付审核。第 9 版正式试考参考 100、部分 20、空卷 0，全已锁定。版本 `authq_c3f90fe7b0dfed8e7aefef5aa88d76a2bcaa7d4630e2f19555ad89cc2efc2feb`。
- 同一考官在 Chrome 追加第 3 仓库和第 3 题，在线创建库存业务拓展，使用自建 inventory.py 与 README.md。第 4 版的部分实现与参考实现等价，真实对照验收失败。经考官更新范围，Agent 仍误用不存在的模块构造器，试考示例声称执行了未跑的测试。通过高级编辑修正，增加同一对象扣减回归、累计需求跨越库存和非正抵消用例。对照实测 10、40、70。第一次交付审核误把部分实现看成 70，且说扣减后实际数量仍是 5。改成每个场景并列显示各实现实测，增加同商品多次超库存的算例。审核通过后，原读取器又拒绝了重复 Markdown 章节。生成文档时现会把正文标题置于原模板下，保留代码围栏。第 15 版通过全部检查，试考客观 70、问答 20、过程 8、锁定 98。版本 `authq_00b75b11a8ec696d53a460cea32a2200d9e2a3231648af2136030a1f504b8b60`。脚本、截图、上传包仅在本地 next 中。上述成功均包含考官核验及修订，不能推断无人介入时模型成功率。
- 本地提交 `5faf8df` 包含 Python 观测协议、旧执行器按摘要回放和公开测试采集修正。预检在授权前不调用模型、不执行代码。当前无第三方依赖运行时之外的编程仓库可保留方案、转本地。新增回归覆盖匿名证据、调用格式、换行保真、源码预检、原模板层级、两种旧执行器与公开脚本直接执行。工作台及编译器共 28 项通过。

### 多题工作台联调续记

- 历史 Bug 题第 8 版发现测试误用 MemoryStorage 实例、部分评分点不要求冻结证据及 C5 矛盾。考官从高级编辑调整，保存后发现文本规范化会误删参考文件末尾换行，已将程序文本从一般字段中分离并精确核对固定版本原文。第 10、11 版审核仍判需核实，改进 C5 的服务端一致性规则，补给审核者实际观测和参考文件摘要。独立审核通过后，第 12 版试考为 14、42、70 客观控制分，考生参考卷客观 70、问答 19、过程 9，发布锁定 98。通过正式事务入库版本 `authq_a3ab95d2afefe34c7df305aa27a18d3ae86f8ea37e90cadfb2a26928dc6e510c`。
- 隔离环境公开测试此前只保证平台入口能采集。新增脚本直接执行入口，工作台和考生端同步显示可用的 unittest 命令。固定基础镜像提供 python，未提供 python3 和 pytest。用 runsc 两个隔离工作区实际执行公开脚本，均采集 1 项，缺陷版退出 1，修复版退出 0。旧绑定保留兼容路径。
- 同一工作台追加代码审阅题，上传自建排期仓库，授权 2 个文件，排除 3 个受限材料和 1 个二进制。第一稿存在总分不够或缺少结构化发现的问题。第 5 版通过结构校验，仍有提示根因的措辞。按考官要求仅改第 1 问，第 7 版因审核者缺旧稿上下文被阻止。补齐历史决定及旧稿，限定局部修改范围。逐字段比较第 9 版与第 5 版，只有第 1 问 body 变化。隔离 PostgreSQL 后端全量复跑 747 项，15 跳过，其余通过，行覆盖 80.1%。

### 本机网页验收 · 新题真实考生路径

- 已发布的《TinyDB 递归冻结与查询缓存准入》在 Chrome 中能回看第 10 版分阶段预览、原文件行号、修订差异并定位到题库。另一账号新任务桌面 1440 和手机 375 宽复查了表单。首次脚本误匹配两处「已入场」文字，退出浏览器丢失入场状态，保留该隔离样本，另建独立房间继续验证。
- Chrome 从考官首页自选组卷，在「我的题库」加入上述新题，刷新后题序与草稿保留。单独的考生浏览器输入新凭证并启动工作区。探索阶段加载真实源码与新材料，未开放五问和终端。考生 Agent 首次读取工具 5 次后在 1024 输出 tokens 截断。本机将考生服务的 `LLM_MAX_OUTPUT_TOKENS` 调为 4096，重启后原有会话和提问保留，继续追问后正确定位 utils.py 第 150 行和 tuple。编辑笔记，刷新确认保留，关闭探索后 Agent 撤销，笔记以只读形式供五问查阅。逐问输入自拟新答卷，五次保存均 200，刷新核实每个答案后提交，刷新保持已提交。
- 真实 `r2_marking_worker.sweep` 对该场考试处理 1 题，复查无待评分题次。Chrome 主页点进待评答卷，核对真实模型 19 个分项建议与引用，建议合计 97。考官依据第五问具体读取操作与第二问对继承关系的说明合并补 1 分并写明缘由，保留第四问的扣分。保存后再确认整场发布，刷新回查 98 分及锁定，首页显示完成 1 场且无阅卷待办。相关截图在 `runtime/phase0/next/t2-*.png`。均为测试身份与隔离数据，未操作共享服务。
- 另一考官从网页创建历史 Bug 题，读取 GitHub TinyDB 00641c7 与 74ab5f7，只有前者 10 个文件作为考试输入，编辑限 tinydb/table.py。Agent 初次提交混合 Python 与 JSON，另有属性链、内置模块、总分 84 等失败。改为分步提出测试、对照实现、题面与评分，补充逐项诊断和受控重试。第 8 版成稿，运行前已识别缺失冻结证据标志。需继续纠正不符合源码的测试输入、生成稿歧义，待独立审核和隔离试考。

### 工作台与发布器联调

- 本地提交 `0f056b8` 为考官主页。新增 PostgreSQL 迁移 `0020_authoring_studio`。在线入口采用 `VIBEEVAL_ONLINE_AUTHORING=1`，旧本地路径独立可用。API 与命题 Worker 分开运行，同任务串行、同账号限一个执行作业，用任务行锁、租约和草稿摘要防止过期写回。平台按任务预留输入、输出和调用次数，传输中断未报用量的保留预扣。业务事件只有步骤、受控工具、状态与计量，不输出底层会话标识。回归使用隔离 PostgreSQL 的两位考官，覆盖并发抢占、租约过期、取消、请求重放、越权、版本恢复及本地题号互斥。工作台、编译器、中继和首页共 24 个 unittest 通过。
- 真实 API 与 Worker 联调。固定 TinyDB edff96a，从 GitHub 获取 55 个可用文件，过滤 8 个受限和 2 个二进制，考官只授权其中 10 个 Python 文件。令 OpenCode 2.5.1 和 DeepSeek 使用未改动的五文件 Skill 命制递归冻结与查询准入五问。首次方案提出不成立的“set 中含列表”，经考官改口后恢复会话并排除。第一份成稿含省略注释、错误路径的引用，被拒绝。改用平台从范围生成证据。第二份把中间变量计入观测，检查数量不符，被拒绝。新增逐步 expect 契约。第 8 版生成成功，但在元组上错误地调用 get，真实执行拒绝。第 9 版采用考官修订，把试考作答与私有标准分开，改正内部路径和笔记权限，补齐引用及核验。runsc 实测按顺序为 FrozenDict、FrozenDict、tuple、FrozenDict、2、true。审核第一次预报多了中间变量，第二次错误判断类型和值，两次都没有获准投用。当前盲推使用由平台从结构化调用生成、不可执行的 Python 展示文本，执行仍使用有限调用协议。
- 运行日志、修订与失败回执保存在本机隔离数据库和 `runtime/phase0/next`。其中的账号、上游连接和源配置不要复制进 Git。发布需要独立的已迁移试考 DB、同构考试应用、实际 runsc 和评分 Worker。未通过所有检查前保留草稿。下面为各阶段先前记录，注意区分测试探针和正式服务。

- 第 9 版改用等义展示后，独立推演与 6 项实测逐项相同。交付复审仍误读了 JSON 引用并提出权限与提交物改进意见。考官修订第 10 版，交付审核也改用相同的展示表达式，通过。原打包脚本输出版本 `authq_cf7db724f2dfdf9b09b2bb3585b1cc0ff6eb353a34157a73de819020253eade5`，候选摘要 `e8b56f68…8d19`。第一次试考因客户端 path 参数重名中止，没有入库。修复后核对并关闭对应容器，增加失败清理；原包重新试考。
- 新发布器首次实证，在隔离 lab_web 的考官账号下经在线接口发起，lab_trial 独立数据库通过真实应用的进程内 HTTP 客户端、runsc、未替换的评分 Worker 和实际 DeepSeek 分别测参考、部分、空卷。试考用时 149 秒。参考答卷首轮引用不符被拒，按既有规则重试后通过。三卷复核后 99、20、0 分，回执前缀分别为 `556c6828bf0a`、`46383eb6e2e0`、`259ed80067a4`，均证明锁定。正式写入同一候选并核对可选。未改共享服务。日志在本机 `trace-current.json` 等，包含私有评分信息。
- 首次全量测试 747 项中 15 跳过、1 项因表清单未跟上迁移失败。补齐七张表后该用例与工作台单测 10 项通过，完整重跑待记录。

### 先前阶段的验证记录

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
