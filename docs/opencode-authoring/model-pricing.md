# 在线命题的模型与参考费用

## 选型依据 · 2026-12-21

按代码阅读、多轮工具、结构化结果、独立复核和用量可核查性筛选。下表为供应商公开标价，每百万文本 Token，依次列出未命中输入、缓存命中输入、输出。价格快照只估算 API 成本，实际结算须以账号账单为准。

| 候选与调用渠道 | 上下文与输出上限 | 公开单价 | 采用范围 |
| --- | --- | --- | --- |
| [DeepSeek Flash](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) | 1M / 384K | 空闲 ¥1 / 0.02 / 4，高峰 ¥2 / 0.04 / 8 | 默认关闭思考。日常访谈和快速起草优先。服务别名目前指向 V4.1-Flash-1214。 |
| [DeepSeek Pro](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) | 1M / 384K | 空闲 ¥4.5 / 0.15 / 13.5，高峰 ¥9 / 0.30 / 27 | 复杂逻辑、边界和反事实核对。默认高强度。服务版本 V4-Pro-0813。 |
| [Gemini Helium](https://aistudio.google.com/docs/models/gemini-helium) 经 [AIHubMix](https://aihubmix.com/model/gemini-helium) | 1,048,576 共享窗口，单次输出默认 65,536 | US$1.65 / 0.0825 / 8.25 | 长材料及多步工具调用。建议低强度，需单独配置并授权。 |
| [Claude Sonnet 5.5](https://platform.claude.com/docs/en/models/sonnet-5-5/overview) | 1M / 128K | US$2 / 0.10 / 10，另计缓存写入 | 支持结构化输出、工具和自适应推理，默认 high。需要不同的思考语义、缓存写入和授权，暂不开放。 |
| [Gemini 4 Neon](https://aistudio.google.com/docs/models/gemini-4-neon) 经 [AIHubMix](https://aihubmix.com/model/gemini-4-neon) | 1,048,576 共享窗口，默认同步输出 65,536 | US$3.30 / 0.165 / 16.50 | 支持工具和结构化结果。原生思考低至 xhigh，默认高。与 Helium 有重叠，三项价格均为两倍，留作后续质量对照。 |
| [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) 经 [AIHubMix](https://aihubmix.com/model/gpt-6.2-sol) | 1,050,000，输入 922K / 输出 128K | US$2 / 0.10 / 10，缓存写入另计 | 适合日常编程和多步工作，不接受 none。长上下文整笔调价，需先验证缓存写入回执。 |
| [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra) 经 [AIHubMix](https://aihubmix.com/model/gpt-6.3-astra) | 1,050,000，输入 922K / 输出 128K | US$8 / 0.40 / 40，缓存写入另计 | 复杂代码推理，固定强度 low、medium、high、xhigh、max。费用较高，暂缓开放。 |

- 通过新专用凭据仅查询 AIHubMix 可用模型目录，列出 Helium、Neon、Sol、Astra。真实付费授权限于 Helium 和直连渠道的 DeepSeek。未向其他模型发送任何材料。Sol 和 Astra 支持工具、结构化输出和 Chat Completions，但需要核对 OpenCode 序列化及高阶缓存计费。AIHubMix 在输入超过 272K 时整笔输入和缓存读写单价加倍，输出单价乘以 1.5。表中为短上下文价，Sol、Astra 的短上下文缓存写入分别为每百万 US$2.50、10。仅凭渠道目录不能确认这些接口的工具行为或实际质量。
- 两个 DeepSeek 型号都支持 JSON、工具和[原生 OpenCode 接入](https://api-docs.deepseek.com/zh-cn/quick_start/agent_integrations/opencode/)。按[思考接口](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/)开放关闭、低、高、最高。保留对旧 medium 请求的兼容解释，实际映射到 high。关闭思考直接发 disabled。
- Helium 的[官方 OpenAI 兼容映射](https://aistudio.google.com/docs/openai)包含 minimal、low、medium、high、xhigh。[渠道说明](https://docs.aihubmix.com/en/api/Gemini-Guides)和[既有实测](helium-2026-12-19.md)支持采用 Chat Completions 及 reasoning_effort，先限制在既有适配范围内。极低仍有思考。上游没有逐次回报实际内部档位，应核验发送参数、返回型号和用量。OpenCode 2.5.1 通过[自定义 OpenAI 兼容提供商](https://opencode.ai/docs/providers/)接入。
- [Flash 与 Pro 实测](flash-pro-2026-12-18.md)、[Flash 开启思考](flash-medium-2026-12-19.md)及 Helium 的历史对照不是全品类排名。提示考官更长推理可能增大输出和等待，保留实测、逐项审核及失败阻断。平台输出限额小于厂商上限，思考与最终答案共用输出窗口。

## 演示计价

默认费率见 [reference_rates.json](../../backend/app/authoring/reference_rates.json)。用服务端环境变量 `VIBEEVAL_AUTHORING_RATE_FILE` 指向同结构的文件可以覆盖。API 和 Worker 必须读取相同的配置。调整时更新版本号，原子替换文件。当前统一展示 CNY，加价 10%，每美元折合 7.00 元，只用于演示。选用便于复算的整数汇率，不代表实时汇率或商业决定。exchange 记录每一单位上游币种兑换多少展示币种，同币种必须为 1。每次请求都有独立快照，历史记录不重定价，展示币种改变时分别合计。

DeepSeek 按请求发出前的北京时间选择价格。周一至周五 09:00–12:00 和 14:00–18:00 采用高峰价，起点包含，终点不含。按供应商说明周末全天空闲。工作日放假按国务院 [2026](https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm) 与 [2027](https://www.gov.cn/zhengce/zhengceku/202611/content_7085102.htm) 放假安排配置，含连续调休假期。这是对公开时段的估算，需对照供应商账单确认调休和跨时段请求归属。缺对应年历的潜在高峰时段不猜价。

上游估算等于（未命中输入 × 输入价 + 已命中输入 × 缓存读价 + 总输出 × 输出价）÷ 1,000,000。平台三项参考单价均乘以快照汇率和（1 + 加价率）。金额用十进制字符串，先合计后展示。缓存已在输入内，Chat Completions 的推理 Token 已在输出内。每次调用只产生一个参考金额。总输入与总输出齐全但缺少缓存分项时，所有输入按较高的输入单价保守估算，保留缓存量未知状态，在明细中提示估算笔数。当前平台费率已含 10% 加价，等于折算后上游估算的 110%，不再额外乘一次。多次流式用量是累积快照，只记最终计数。中途截断只保留可确认的输入分项。缺总量、总量矛盾、缺旧费率或无法换汇时，标注待核对。只有部分调用可核算时，仅显示该部分合计并明确标注。没有支付、扣款或订单。

见[实测记录和回放明细](model-acceptance-2026-12-21.md)。同一环节采用不同单价时，按时段或费率分行列示，展开可核对每组发起时间、版本及单价。时间以北京时间显示。

## 接入与数据边界

- API 与命题 Worker 的 VIBEEVAL_AUTHORING_MODELS 必须一致。缺省为 deepseek-flash,deepseek-v4-pro。开启第三个型号须显式追加 gemini-helium。通过服务端目录收窄型号，浏览器不能指定供应商地址、密钥、原始请求参数或单价。未列入目录的选择不可提交。新适配器要在 [catalog.py](../../backend/app/authoring/catalog.py) 声明上下文、思考档位和默认值，并实现网关请求、工具回传和计量测试。
- 可选环境变量 `VIBEEVAL_AUTHORING_EFFORTS` 使用 JSON 对象进一步收窄档位，例如 `{"deepseek-flash":["none","low"],"deepseek-v4-pro":["low","high"],"gemini-helium":["minimal","low"]}`。不提供该项则沿用各适配器的原有档位。指定空列表关闭对应型号，未知档位无效，缺省档位被移除后使用目录中第一个可用项。格式错误或出现未知型号时关闭命题菜单，修正配置后重启对应服务。旧版证明仍按原来的能力核验。
- DeepSeek 的 Worker 使用 VIBEEVAL_AUTHORING_LLM_API_KEY 和可选的 VIBEEVAL_AUTHORING_LLM_BASE_URL。启用 Helium 的 Worker 还需专用 VIBEEVAL_AUTHORING_AIHUBMIX_API_KEY，默认地址为 https://aihubmix.com/v1，可用 VIBEEVAL_AUTHORING_AIHUBMIX_BASE_URL 指向受信任的代理。禁止把真实密钥放到 API 菜单、模型上下文、沙箱、命令行参数、构建环境或仓库中。仅允许 HTTPS 或回环 HTTP。不同供应商的凭据独立。单一渠道缺配置时另一渠道仍可运行。浏览器只读运营方允许的目录，不能探测 Worker 的密钥或余额，未配置好时应先从目录移除相应型号。若所有渠道均缺配置则 Worker 启动失败。
- 费用可按当前题、整个任务和型号汇总。继续展开可看到每个命题环节的型号、档位、费率、输入、命中、输出、推理与发起时的修订号。各维度是对同一批请求的不同分组。等待回执与中断后尚占用的上限分开提示，均不计入已用金额。命题任务的预算沿用原有保守规则，用请求字节数估计输入上限，用实际请求的 max_tokens 作为输出上限。回执抵达后按对应请求编号更新。试考另有请求限制。
- 一个题号一套设置，命题、验证中的模型推演、独立审核和后续修订同选项。审核独立于起草会话。档位变化只影响后续发起的操作。自动衔接冻结原配置。相同配置可复用合格审核结论，不同配置需要新的模型复核。已有实测和封存版本按原协议核查。已入库题可另选咨询模型，题面和评分保持冻结。试考沿用评分服务配置，正式考试独立计量。
- AIHubMix 需要考官对该题的源码与原题范围另行确认。勾选同意才允许将所选源码、原始材料、必要历史对话和草稿交给 AIHubMix 及 Google 处理。来源变化时重核授权。Helium 工具签名仅在宿主侧当前会话内回传，模型 API 密钥不进入容器。
- 模型和授权用已有事件及版本校验保存。费率和用量保存在既有任务的每次调用记录中，无新增数据库表。Web 端通过 /studio 打开历史，事件通知后由 /usage 获取轻量明细。重新登录从服务器恢复。风险复核、回执复用和归档操作不重新计价。旧试考的评分尝试若缺少型号或单价，仅以可还原的计数展示。
