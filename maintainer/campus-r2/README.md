# 校园题库 · 考官手册

R2 公共题库共 40 道。原有的 4 道固定题、4 道会议室预约题和 12 道校园题全部保留。本次新增食堂、运动会、校报、失物招领和创客工坊 5 个场景，各 4 道题。此目录维护其中的 32 道校园题。每题独立计 100 分，使用 Python 3.12 标准库，Bug 修复题均为原创复现练习。

| 题型 | 固定题 | 预约题 | 前三组校园题 | 本次新增 | 合计 |
| --- | --- | --- | --- | --- | --- |
| 仓库理解 | 1 | 1 | 3 | 5 | 10 |
| 代码审阅 | 1 | 1 | 3 | 5 | 10 |
| 业务拓展 | 1 | 1 | 3 | 5 | 10 |
| Bug 修复 | 1 | 1 | 3 | 5 | 10 |

在仓库内查看 [预约题手册](../booking-r2/README.md)、[TinyDB 固定题](../../problems/tinydb-pilot-v1/开始试答.md)、[Datasette 列统计](../../problems/datasette-r2/column-statistics/README.md) 和 [Datasette 筛选与分页](../../problems/datasette-r2/facet-pagination/README.md)。固定题沿用原来的考试资源。校园题源码在 `problems/campus-r2`，命题文档和评阅材料在 `maintainer/campus-r2`。只有考官可以查看整份命题文档。

## 本次新增的 20 题

| 题号及命题文档 | 题目 | 题型 | 分钟 | 核心考点 |
| --- | --- | --- | --- | --- |
| [canteen-cart](canteen-cart/QUESTION.md) | 食堂 · 购物车里的两种价格 | 仓库理解 | 20 + 15 | 追踪菜品导入、相邻行合并和价格快照 |
| [meet-timer](meet-timer/QUESTION.md) | 运动会 · 计时门如何认定一圈 | 仓库理解 | 20 + 15 | 推导交错打卡的过滤、分圈和迭代器消费顺序 |
| [press-history](press-history/QUESTION.md) | 校报 · 追踪草稿的撤销与重做 | 仓库理解 | 20 + 15 | 区分规范化后的相等性、历史栈和编辑分支 |
| [lost-index](lost-index/QUESTION.md) | 失物招领 · 公告检索与撤回 | 仓库理解 | 20 + 15 | 追踪分词、倒排索引更新与多词查询 |
| [maker-cache](maker-cache/QUESTION.md) | 创客工坊 · 哪一次会重新渲染 | 仓库理解 | 20 + 15 | 辨析缓存键、访问顺序与最久未使用项的淘汰 |
| [canteen-audit](canteen-audit/QUESTION.md) | 食堂 · 满减券结算审阅 | 代码审阅 | 20 + 10 | 审阅参与活动的小计和抵扣范围 |
| [meet-audit](meet-audit/QUESTION.md) | 运动会 · 跳远成绩榜审阅 | 代码审阅 | 20 + 10 | 审阅个人最佳成绩与并列后的名次 |
| [press-audit](press-audit/QUESTION.md) | 校报 · 首页选稿规则审阅 | 代码审阅 | 20 + 10 | 核对展示数量、稿件审批和有效期的共同约束 |
| [lost-audit](lost-audit/QUESTION.md) | 失物招领 · 分站未结工单审阅 | 代码审阅 | 20 + 10 | 审阅分站工单标识和多次上报的最终状态 |
| [maker-audit](maker-audit/QUESTION.md) | 创客工坊 · 板材采购单审阅 | 代码审阅 | 20 + 10 | 核对逐批用板量与同材质批次汇总 |
| [canteen-pickup](canteen-pickup/QUESTION.md) | 食堂 · 取餐柜分批装单 | 业务拓展 | 50 + 10 | 根据出餐顺序和柜容量生成整单取餐批次 |
| [meet-relay](meet-relay/QUESTION.md) | 运动会 · 三棒接力选人 | 业务拓展 | 50 + 10 | 在分棒资格和人员互斥约束下选出总耗时最短的阵容 |
| [press-wrap](press-wrap/QUESTION.md) | 校报 · 窄栏排版与长词换行 | 业务拓展 | 50 + 10 | 实现保留段落边界的贪心换行与超长词拆分 |
| [lost-match](lost-match/QUESTION.md) | 失物招领 · 筛选相似失物 | 业务拓展 | 50 + 10 | 按标签集合相似度、日期差和编号确定候选顺序 |
| [maker-cut](maker-cut/QUESTION.md) | 创客工坊 · 含锯缝的下料计划 | 业务拓展 | 50 + 10 | 实现按长度降序、优先复用最早可用原料的排料策略 |
| [canteen-refund](canteen-refund/QUESTION.md) | 食堂 · 修复重复退款与超额退款 | Bug 修复 | 40 + 10 | 修复退款额度校验和请求号的订单作用域 |
| [meet-result](meet-result/QUESTION.md) | 运动会 · 修复接力完赛榜 | Bug 修复 | 40 + 10 | 修复撤销记录未生效和缺棒队伍误上榜 |
| [press-feed](press-feed/QUESTION.md) | 校报 · 修复同日稿件翻页 | Bug 修复 | 40 + 10 | 修复复合游标跳过同日稿件和末页空翻 |
| [lost-bins](lost-bins/QUESTION.md) | 失物招领 · 修复储物格串件 | Bug 修复 | 40 + 10 | 修复储物格之间和外部查询结果之间的可变列表共享 |
| [maker-power](maker-power/QUESTION.md) | 创客工坊 · 修复多机电量汇总 | Bug 修复 | 40 + 10 | 分设备追踪累计电表读数并正确处理清零 |

## 已有的 12 道校园题

| 题号 | 题目 | 题型 | 分钟 | 核心考点 |
| --- | --- | --- | --- | --- |
| library-route | 图书馆 · 追踪预约和释放记录 | 仓库理解 | 20 + 15 | 追踪书目清洗、占位和事件快照之间的数据流 |
| course-plan | 选课 · 先修课依赖与环路定位 | 仓库理解 | 20 + 15 | 跟踪递归访问顺序、已修剪枝和环检测 |
| shuttle-feed | 校车 · 到站看板如何合并推送 | 仓库理解 | 20 + 15 | 区分消息序号、看板版本和到站时间 |
| library-audit | 图书馆 · 核对多册逾期账单 | 代码审阅 | 20 + 10 | 审阅宽限期与不同层级的封顶规则 |
| course-audit | 选课 · 成绩更正版本审阅 | 代码审阅 | 20 + 10 | 审阅有效成绩筛选与版次冲突规则 |
| shuttle-audit | 校车 · 团体候车队列审阅 | 代码审阅 | 20 + 10 | 审阅团队容量核算与同线路的排队公平性 |
| library-notices | 图书馆 · 按读者生成到期提醒 | 业务拓展 | 50 + 10 | 实现按读者分组、筛选和排序的只读提醒 |
| course-rounds | 选课 · 多轮志愿分配 | 业务拓展 | 50 + 10 | 实现按轮次处理的选课分配，保护较高志愿优先权 |
| shuttle-next | 校车 · 停运期间的下一班车 | 业务拓展 | 50 + 10 | 在循环时刻表与绝对停运区间中检索下一班车 |
| library-transfer | 图书馆 · 修复跨馆调拨库存 | Bug 修复 | 40 + 10 | 修复库存累计错误和失败调拨残留的写入 |
| course-clashes | 选课 · 找回漏报的排课冲突 | Bug 修复 | 40 + 10 | 修复周次集合交叠及区间判断不对称 |
| shuttle-fare | 校车 · 修复换乘计费窗口 | Bug 修复 | 40 + 10 | 修复临界时刻扣费和免费换乘滚动续期 |

## 八套校园题分卷建议

每套从四个场景各取一道，覆盖四种题型，满分 400 分，净作答时间合计 175 分钟，不含过渡时间。每题独立发放，切换题目时更换源码目录。八套覆盖全部 32 道校园题，不重复使用题目。各卷难度尚未用真实试考数据校准。

| 卷别 | 仓库理解 | 代码审阅 | 业务拓展 | Bug 修复 |
| --- | --- | --- | --- | --- |
| A | library-route | course-audit | shuttle-next | canteen-refund |
| B | course-plan | shuttle-audit | canteen-pickup | meet-result |
| C | shuttle-feed | canteen-audit | meet-relay | press-feed |
| D | canteen-cart | meet-audit | press-wrap | lost-bins |
| E | meet-timer | press-audit | lost-match | maker-power |
| F | press-history | lost-audit | maker-cut | library-transfer |
| G | lost-index | maker-audit | library-notices | course-clashes |
| H | maker-cache | library-audit | course-rounds | shuttle-fare |

## 试做与评阅

在导出的考官包中按题号找到题目。第一阶段只分发对应的「阶段1.zip」。编程题在解压后的工程根目录运行 `python -m unittest discover -s tests -v`。阅读题可用 Agent 及笔记，审阅题只读源码，编程题可用终端和 Agent。第一阶段结束时收取并固定成果，再发同题「阶段2.zip」。第二阶段依题面只读源码、笔记或冻结代码，独立作答。离线试用由考官负责计时、收卷和权限。

「仅考官.zip」包含原始 QUESTION.md 和私有核对材料。仓库理解参考答案直接列在文档里。审阅与编程题另附参考实现。编程题两组公开、五组私有，每组 10 分，另有问答 20 分、过程 10 分。不要把考官包、私有检查、参考实现或整份命题文档发给考生。考生提交只能交给受控的隔离环境运行。

## 项目内使用

从项目根目录运行以下操作，输出目录需为新目录。

- `python maintainer/campus-r2/verify.py` 仅运行版本库中可信的初始样例和参考实现。核对每个预期失败的测试名及数量。
- `python maintainer/campus-r2/export.py practice-campus` 生成分阶段材料和独立考官包。打包前检查初始源码、参考实现摘要与第一阶段题面。
- `python maintainer/campus-r2/export.py practice-new --expansion` 只生成此次新增 20 题的分阶段材料。每个题号下有阶段 1、阶段 2、仅考官三个独立 ZIP。
- `python maintainer/campus-r2/export.py source-new --expansion --source-only` 每题仅导出 `src/*.py`。在支持在线命题的版本中，将单题源码 ZIP 用作命题素材。选中全部源码，理解与审阅题只读，编程题仅勾选对应源文件可写。为平台生成的 `tests/test_public.py` 保留路径。仍需按流程确认需求、审核、试考和发布。
- 考官端新建出题任务后，在装有后端依赖的环境运行 `python maintainer/campus-r2/export.py upload-campus --task 实际任务编号`。工具调用项目内的打包器与后端校验器，每题生成一个私有 ZIP。请在对应的任务内上传，保留稳定的题号，勿上传离线试做包。
- 已有旧题时，在上述命令末尾加 `--expansion` 即可仅打包此次新增的 20 题。私有题包包含评分与答案，不能当成源码 ZIP 提交给在线命题模型。
- 部署时同步 backend/app/admin/campus_catalogue.json 与已有 booking_catalogue.json。公共目录展示首阶段预览。导入后要在平台登记相应的只读或可写工作区、每阶段可见内容和权限、评分规则及编程题隔离测试，再进行发布验收。当前没有在线绑定，不能作为已就绪题直接组卷。
