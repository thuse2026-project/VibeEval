# VibeEval R2 联调交接

本分支从 PR #19 的 `e582de5` 分出。合并前请先核对 #19 是否已进入主分支。若尚未合并，可在 GitHub 上以 `codex/dynamic-paper-integration` 为比较基线查看本次增量。

## 两端入口

R2 入口由 [datasette_preview.py](../backend/examples/datasette_preview.py) 提供。访问根路径后进入考生入场页，右上角可进入 `/admin/login`。两端共用[图标](../frontend/public/vibeeval-icon.png)，保留考官登录和考生入场验证。前端构建后在 frontend 下执行 `node tests/entry-smoke.mjs` 可检查两种屏宽和入口跳转。该测试模拟未登录响应，不能替代真实联调。

## 题库与评分

四题使用[会议室预约基线源码](../problems/python-debug-01/src/booking.py)。版本固定在 `47a3e35774194b149446c3cc4dbf649bf74928bd`。每份 QUESTION.md 包含两个阶段的题面、评分标准、参考答案或实现说明。以下链接仅供命题和评阅人员使用，考试前应核对仓库可见范围。审阅与修复题分卷使用。

| 题目与评分 | 作答与材料 |
| --- | --- |
| [仓库理解 · 预约记录与取消快照](../maintainer/booking-r2/booking-snapshots/QUESTION.md) | 只读源码与五问，逐问参考答案在私有评分段 |
| [代码审阅 · 会议室预约冲突审阅](../maintainer/booking-r2/booking-audit/QUESTION.md) | 只读源码与结构化报告，两个参考发现在私有评分段 |
| [业务拓展 · 查询会议室有效预约](../maintainer/booking-r2/booking-window/QUESTION.md) | [公开测试](../maintainer/booking-r2/window_public.py) · [参考实现](../maintainer/booking-r2/window_reference.py) |
| [Bug 修复 · 相邻预约与取消后重订](../maintainer/booking-r2/booking-repair/QUESTION.md) | [公开测试](../problems/python-debug-01/tests/test_public.py) · [参考实现](../maintainer/python-debug-01/reference/booking.py) |

共享资源包括[私有回归测试](../maintainer/booking-r2/checks.py)、[基线与参考版对照工具](../maintainer/booking-r2/verify.py)和[导出与上传说明](../maintainer/booking-r2/README.md)。不要把命题目录或含答案的整包挂进考生工作区。

考官可以在公共题库展开[首阶段目录](../backend/app/admin/booking_catalogue.json)。四个新条目均为待绑定，原固定卷内容保持不变。正式组卷需要接入 Booking 的源码工作区、各阶段权限、问答及报告评阅规则和隔离运行的编程测试。请在测试考场核对阶段切换、冻结、恢复、交卷和评分，再开放选题。请勿直接将状态改为 ready。

## 公网入口待确认项

请管理员先确认公网服务授权、固定公网 IPv4、80 和 443 的防火墙规则，以及该 IP 能否使用独立的默认 HTTPS 站点。端口 18085 只是回环监听示例。服务器仍须保留原有数据库、题目镜像、评分进程和服务端配置。

[部署说明](../deploy/PUBLIC-IP.md)包含 [Nginx 配置生成器](../deploy/public_ip.py)、[网站服务](../deploy/vibeeval-r2.service)、[维护服务](../deploy/vibeeval-maintain.service)、IP 证书申请与自动续期、验证和回退。仓库不包含服务器密钥或实际部署环境。本次交接未变更服务器。请在获准的服务器完成部署后断开 SSH，用外网设备从同一个 HTTPS 根地址分别验证两端，再将网址发给老师。
