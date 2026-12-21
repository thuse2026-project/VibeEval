# 在线命题的模型与参考费用

## 选型依据 · 2026-12-21

按代码阅读、多轮工具、结构化结果、独立复核和用量可核查性筛选。下表为供应商公开标价，每百万文本 Token，依次列出未命中输入、缓存命中输入、输出。价格快照只估算 API 成本，实际结算须以账号账单为准。

| 候选与调用渠道 | 上下文与输出上限 | 公开单价 | 采用范围 |
| --- | --- | --- | --- |
| [DeepSeek Flash](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) | 1M / 384K | 空闲 ¥1 / 0.02 / 4，高峰 ¥2 / 0.04 / 8 | 默认关闭思考。日常访谈和快速起草优先。服务别名目前指向 V4.1-Flash-1214。 |
| [DeepSeek Pro](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) | 1M / 384K | 空闲 ¥4.5 / 0.15 / 13.5，高峰 ¥9 / 0.30 / 27 | 复杂逻辑、边界和反事实核对。默认高强度。服务版本 V4-Pro-0813。 |
| [Gemini Helium](https://aistudio.google.com/docs/models/gemini-helium) 经 [AIHubMix](https://aihubmix.com/model/gemini-helium) | 1,048,576 共享窗口，单次输出默认 65,536 | US$1.65 / 0.0825 / 8.25 | 长材料及多步工具调用。建议低强度，需单独配置并授权。 |
| [Claude Sonnet 5.5](https://platform.claude.com/docs/en/models/sonnet-5-5/overview) | 1M / 128K | US$2 / 0.10 / 10，另计缓存写入 | 支持结构化输出、工具和自适应推理，默认 high。需要不同的思考语义、缓存写入和授权，暂不开放。 |
| [GPT-6.2 Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra) | 1,050,000，输入 922K / 输出 128K | 短上下文 US$8 / 0.40 / 40，另计缓存写入 | 支持代码、工具和结构化输出，不接受 none，输入超过 272K 整笔阶梯调价。本轮没有必要引入这组定价和额外授权。 |

- 两个 DeepSeek 型号都支持 JSON、工具和[原生 OpenCode 接入](https://api-docs.deepseek.com/zh-cn/quick_start/agent_integrations/opencode/)。按[思考接口](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/)开放关闭、低、高、最高。保留对旧 medium 请求的兼容解释，实际映射到 high。关闭思考直接发 disabled。
- Helium 的[官方 OpenAI 兼容映射](https://aistudio.google.com/docs/openai)包含 minimal、low、medium、high、xhigh。[渠道说明](https://docs.aihubmix.com/en/api/Gemini-Guides)和[既有实测](helium-2026-12-19.md)支持采用 Chat Completions 及 reasoning_effort，先限制在既有适配范围内。极低仍有思考。上游没有逐次回报实际内部档位，应核验发送参数、返回型号和用量。OpenCode 2.5.1 通过[自定义 OpenAI 兼容提供商](https://opencode.ai/docs/providers/)接入。
- [Flash 与 Pro 实测](flash-pro-2026-12-18.md)、[Flash 开启思考](flash-medium-2026-12-19.md)及 Helium 的历史对照不是全品类排名。提示考官更长推理可能增大输出和等待，保留实测、逐项审核及失败阻断。平台输出限额小于厂商上限，思考与最终答案共用输出窗口。

## 演示计价

默认费率见 [reference_rates.json](../../backend/app/authoring/reference_rates.json)。用服务端环境变量 `VIBEEVAL_AUTHORING_RATE_FILE` 指向同结构的文件可以覆盖。API 和 Worker 必须读取相同的配置。调整时更新版本号，原子替换文件。当前统一展示 CNY，加价 10%，每美元折合 7.00 元，只用于演示。选用便于复算的整数汇率，不代表实时汇率或商业决定。exchange 记录每一单位上游币种兑换多少展示币种，同币种必须为 1。每次请求都有独立快照，历史记录不重定价，展示币种改变时分别合计。

DeepSeek 按请求发出前的北京时间选择价格。周一至周五 09:00–12:00 和 14:00–18:00 采用高峰价，起点包含，终点不含。按供应商说明周末全天空闲。工作日放假按国务院 [2026](https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm) 与 [2027](https://www.gov.cn/zhengce/zhengceku/202611/content_7085102.htm) 放假安排配置，含连续调休假期。这是对公开时段的估算，需对照供应商账单确认调休和跨时段请求归属。缺对应年历的潜在高峰时段不猜价。

上游估算等于（未命中输入 × 输入价 + 已命中输入 × 缓存读价 + 总输出 × 输出价）÷ 1,000,000。平台三项参考单价均乘以快照汇率和（1 + 加价率）。金额用十进制字符串，先合计后展示。缓存已在输入内，Chat Completions 的推理 Token 已在输出内。缺分档且单价不同、总量矛盾、缺旧费率或无法换汇时只提供可核实部分。没有支付、扣款或订单。
