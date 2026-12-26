# 第一课：什么是 Agent（智能体）

> 依据仓库 `units/en/unit1/` 英文源稿整理 · 面向 8 年 Java 经验、转向 AI Native 的学习者
> 对应课程：Hugging Face AI Agents Course · Unit 1. Introduction to Agents

---

## 0. 结论先行（30 秒版）

1. **Agent 是一个系统，不是一个模型。** 它 = 「AI 模型（大脑）+ 工具与能力（身体）」组成的运行时，在**循环**中推理、行动、观察，直到用户目标达成。
2. **LLM 在 Agent 里只做一件事：根据当前上下文，决定下一步做什么。** 它只输出文本，不执行任何工具；真正调工具的是 Agent 的运行时（runtime）。
3. **Agent 与「直接调用 LLM」的分水岭是控制流归属。** 直接调用是「一次请求 → 一次响应」，控制流写死在你的代码里；Agent 是「LLM 的输出决定程序下一步走向」，控制流由模型在运行时决定。
4. **判断一个系统是不是 Agent，看它有没有闭环**：行动的结果（Observation）是否被回灌进上下文，并影响下一次决策。没有回灌，就只是「带工具的一次性调用」。

一句话面试版：

> 「Agent 是以 LLM 为推理内核、能够调用外部工具与环境交互、并根据观察结果迭代调整直至完成目标的系统。它和直接调 LLM 的区别不在是否用了模型，而在控制流是否由模型动态决定。」

---

## 1. 先建立直觉：Alfred 煮咖啡

源稿用了一个类比（[units/en/unit1/what-are-agents.mdx](units/en/unit1/what-are-agents.mdx)）：

你说「Alfred，请给我来杯咖啡」。Alfred 会：

1. **理解**自然语言请求；
2. **推理与规划**：去厨房 → 用咖啡机 → 煮 → 端回来；
3. **行动**：从它知道的工具列表里选「咖啡机」并启动；
4. **交付**：把咖啡端给你。

这四步对应 Agent 的四个能力：**理解（understand）→ 推理规划（reason & plan）→ 行动（act）→ 与环境的交互结果（observe）**。

课程对 Agent 的正式定义（原文）：

> An Agent is a system that leverages an AI model to interact with its environment in order to achieve a user-defined objective. It combines reasoning, planning, and the execution of actions (often via external tools) to fulfill tasks.

译文：

> **Agent 是一个利用 AI 模型与环境交互、以达成用户定义目标的系统。它把推理、规划和动作执行（通常借助外部工具）结合起来完成任务。**

拆成两部分（这是本课最重要的心智模型）：

| 部分 | 课程原话 | 负责什么 | Java 类比 |
| --- | --- | --- | --- |
| **大脑 The Brain** | AI Model | 推理、规划、决定「下一步采取哪个 Action」 | 策略层 / 决策器（policy），无状态、纯函数式 |
| **身体 The Body** | Capabilities and Tools | 一切「被装备」的能力，决定**可能行动的范围** | 注入的 Bean / 外部依赖（DB、HTTP client、脚本执行器） |

关键一句：**「可能行动的范围」取决于 Agent 被装备了什么。** 人没有翅膀，所以「飞」不是一个可执行的 Action；你的 Agent 没接数据库，它就不可能「查订单」。这直接对应后面「工具设计决定 Agent 上限」的工程结论。

### 1.1 Agency 是程度，不是布尔值

源稿给了一张非常值得记住的谱系表（同文件，摘自 smolagents conceptual guide）。它回答了「到底多自动才算 Agent」：

| 能力等级 | 描述 | 常见称谓 | 代码形态 |
| --- | --- | --- | --- |
| ☆☆☆ | Agent 输出不影响程序流程 | Simple processor | `process_llm_output(llm_response)` |
| ★☆☆ | 输出决定基本控制流 | Router | `if llm_decision(): path_a() else: path_b()` |
| ★★☆ | 输出决定调用哪个函数 | Tool caller | `run_function(llm_chosen_tool, llm_chosen_args)` |
| ★★★ | 输出决定是否继续迭代 | Multi-step Agent | `while llm_should_continue(): execute_next_step()` |
| ★★★ | 一个 agentic workflow 触发另一个 | Multi-Agent | `if llm_trigger(): execute_agent()` |

**面试常考点**：很多人把「用了 LLM + 有工具」就叫 Agent。按这张表，`Router` 和 `Tool caller` 只是**部分 agentic**；真正意义上的 Agent 至少到 ★★★——**模型掌握循环的继续/终止权**。反过来，这也是工程上控制成本与风险的抓手：不是所有场景都需要 ★★★。

---

## 2. LLM 在 Agent 里到底扮演什么角色

对应源稿：[units/en/unit1/what-are-llms.mdx](units/en/unit1/what-are-llms.mdx)

### 2.1 先还原 LLM 的本质

- LLM 是**解码器（decoder）架构**的 Transformer，参数量通常在十亿级；代表：GPT-4、Llama 3、Gemma、Mistral、SmolLM2、DeepSeek-R1。
- 它的全部工作只有一句：**给定前面的 token 序列，预测下一个 token**。
- 它是**自回归（autoregressive）**的：这一轮的输出接回输入，循环直到生成 **EOS（End Of Sequence）** 特殊 token 才停。
- 它受 **context length（上下文长度）** 限制，也就是它能「注意到」的最大 token 数。
- 它**只能生成文本**。这一点是理解「为什么需要 Tools」的根。

> 工程直觉：LLM ≈ 一个无状态、按 token 计费、输出不确定的远程函数 `String generate(String prompt)`。把它当 RPC 看，很多设计问题会立刻清晰。

### 2.2 LLM 在 Agent 中的三项职责

源稿明确列出 LLM 作为「Agent 的大脑」负责：

1. **理解自然语言**：把人类指令翻译成可操作的目标；
2. **推理与规划**：分析信息、做决策、拆解步骤；
3. **决定行动**：选定工具、生成参数（并决定何时停止）。

### 2.3 LLM **不**负责什么（这里最容易答错）

| 常见误解 | 事实 |
| --- | --- |
| 「LLM 会调用工具」 | ❌ LLM 只能**生成一段表示工具调用的文本**（如 `call weather_tool('Paris')`），由 Agent 解析后**代为执行**。 |
| 「LLM 记得对话历史」 | ❌ 模型不记忆。每次都是把**全部消息拼成一个 prompt 重新读一遍**（见 [units/en/unit1/messages-and-special-tokens.mdx](units/en/unit1/messages-and-special-tokens.mdx)：「The model does not remember the conversation: it reads it in full every time.」） |
| 「LLM 知道今天的天气」 | ❌ 它的知识截止于训练数据。要实时数据必须给工具，否则会**幻觉（hallucination）**。 |
| 「模型即 Agent」 | ❌ 模型只是大脑。没有运行时、没有工具、没有循环，就只是聊天补全。 |

### 2.4 最小机制：stop and parse

因为 LLM 只会吐文本，Agent 要能「用」它的输出，必须约定格式并**在动作描述完整后停止生成**（[units/en/unit1/actions.mdx](units/en/unit1/actions.mdx)）：

```json
Thought: I need to check the current weather for New York.
Action:
{
  "action": "get_weather",
  "action_input": {"location": "New York"}
}
```

运行时（runtime）随后：**解析 → 定位工具 → 注入参数 → 执行 → 把结果作为 Observation 追加进上下文 → 再次调用 LLM**。

这就是整个 Agent 的机械原理，剩下的都是工程质量问题。

---

## 3. 核心对比：AI Agent vs 直接调用 LLM

这是本课最该讲透、也是面试最爱追问的一点。课程用「agency 谱系」和「Tools / Messages」两节间接给出了答案，下面把工程含义显式化。

### 3.1 一张表看清差别

| 维度 | 直接调用 LLM | AI Agent |
| --- | --- | --- |
| **交互形态** | 单次请求-响应（1 次模型调用） | 多轮循环（N 次模型调用 + M 次工具调用） |
| **控制流** | 由**你的代码**决定，模型只产出内容 | 由**模型输出**决定下一步（分支/继续/终止） |
| **能否影响外部世界** | 不能，只能返回文本 | 能，通过 Tools 读写真实系统 |
| **能否获取实时/私有数据** | 不能（除非你手工塞进 prompt） | 能，检索/API 在循环内按需获取 |
| **错误恢复** | 无。错了只能由调用方重试 | 有。Observation 带回错误，模型可换策略重试 |
| **状态** | 无状态，历史由调用方保管 | 上下文即状态，每轮全量重放（无服务端 session） |
| **延迟 / 成本** | 1×，可预测 | N×，随步数增长，需设上限 |
| **确定性** | 相对可控（temperature 可调 0） | 路径不确定，难复现，需 trace/评估 |
| **典型失败模式** | 幻觉、知识过期、答非所问 | 死循环、工具误用、错误级联、prompt injection、成本失控 |
| **可测试性** | 输入输出断言即可 | 需评估轨迹（trajectory）+ 单步工具测试 |

### 3.2 代码级差异（Java 视角）

```java
// ① 直接调用：控制流在你手里，模型只是"内容生成器"
String answer = llm.chat("帮我查一下纽约的天气");
// 模型不知道天气，只能编 —— 它没有任何获取数据的手段



// ② Agent：控制流交给模型，你的代码只负责"执行 + 回灌"
List<Message> messages = new ArrayList<>();
messages.add(system("你是天气助手，可用工具：get_weather(location)。以 JSON 输出 action。"));
messages.add(user("纽约现在天气如何？"));

while (step++ < MAX_STEPS) {                  // 循环上限 = 成本与死循环的保险丝
    String out = llm.chat(render(messages));   // 1. Thought + 可能的 Action
    Decision d = parse(out);                   // 2. stop & parse
    if (d.isFinal()) return d.answer();        // 3. 模型宣布结束
    Observation obs = tools.call(d);           // 4. 由 runtime 执行，不是模型
    messages.add(obs.asMessage());             // 5. 回灌上下文 —— 这一步才叫"闭环"
}
throw new IllegalStateException("超出最大步数");
```

差别不在「有没有用大模型」，而在**第 4 步和第 5 步是否存在**，以及**第 3 步的终止权归谁**。

用 Java 生态打比方：

- 直接调 LLM ≈ 一次 `RestTemplate.getForObject()`，同步、无状态、失败即抛。
- Agent ≈ 一个**编排层**（BPMN 流程引擎 / 状态机 / 游戏主循环）：LLM 是其中的「策略函数」，Tools 是注入的下游依赖，System Prompt 是「配置 + 接口契约」，Observation 是返回值或异常栈。
- 「模型不记忆」≈ 无状态服务，客户端每轮重发全量上下文。

### 3.3 什么时候**不该**用 Agent（面试加分项）

课程强调 Agent 的价值在于「与环境交互」，但工程上必须能说出边界：

- **任务确定性高**（如固定格式转换、分类、摘要）→ 直接调用 + 结构化输出更便宜、更稳定；
- **延迟/成本预算紧**（在线高并发接口）→ 多步循环不可接受；
- **强合规、强可审计流程** → 需要固定路径，模型只做局部判断（即谱系里的 Router / Tool caller）；
- **工具本身有破坏性**（转账、删库）→ 必须加人工确认或权限隔离，不能交给 ★★★ 自主循环。

> 结论句：**Agent 买的是「开放式任务的适应性」，付的是「延迟、成本、不确定性」。** 能一句话说清这个 trade-off，面试基本不会失分。

---

## 4. Agent 的运行机制：Thought → Action → Observation

对应源稿：[units/en/unit1/agent-steps-and-structure.mdx](units/en/unit1/agent-steps-and-structure.mdx)、[thoughts.mdx](units/en/unit1/thoughts.mdx)、[actions.mdx](units/en/unit1/actions.mdx)、[observations.mdx](units/en/unit1/observations.mdx)

### 4.1 三个环节

| 环节 | 是什么 | 谁在做 | Java 类比 |
| --- | --- | --- | --- |
| **Thought** | 内部推理与规划，「下一步该干什么」 | LLM | 决策逻辑 / 策略计算 |
| **Action** | 调用工具并传参（JSON 或代码块） | LLM 生成，**runtime 执行** | 发一次下游调用 |
| **Observation** | 工具返回的结果、报错、日志 | 环境（工具） | 返回值 / 异常 / 状态变更 |

循环结构等价于一个 **while 循环**，直到目标达成（或达到步数上限）。

### 4.2 天气 Agent 走一遍

用户问：「纽约现在天气怎么样？」

```text
Thought     用户要纽约实时天气，我有 get_weather 工具，先取数据。
Action      {"action": "get_weather", "action_input": {"location": "New York"}}
Observation Current weather in New York: partly cloudy, 15°C, 60% humidity.
Thought     拿到数据了，可以作答。
Final Answer 纽约当前多云，15°C，湿度 60%。
```

注意三个细节，都是考点：

1. **Observation 是被「追加」到 prompt 末尾的**，不是模型自己想起来的；
2. 如果 Observation 是报错，模型会**重新进入循环**换策略——这就是「动态适应」；
3. 工具让 Agent **超越静态知识**，这是它区别于纯 LLM 的核心价值。

### 4.3 ReAct vs CoT（务必分清）

| 特征 | Chain-of-Thought (CoT) | ReAct |
| --- | --- | --- |
| 逐步推理 | ✅ | ✅ |
| 调用外部工具 | ❌ | ✅（Action + Observation） |
| 适用场景 | 逻辑、数学、纯内部推理 | 需要外部信息、多步动态任务 |
| 本质 | **提示技巧**（"Let's think step by step"） | **提示技巧 + 与环境交互的循环** |

补充一个易混点：DeepSeek-R1、OpenAI o1 这类「先思考再回答」的模型，用 `<think>` 标签把推理段与答案段分开，那是**训练阶段学到的能力**，不是 ReAct/CoT 这种 prompt 层面的技巧。

### 4.4 三个易错概念

- **Action ≠ Tool**。Tool 是能力（函数）；Action 是一次具体操作，可能组合多个 Tool 才完成（源稿明确提示）。
- **JSON Agent / Code Agent / Function-calling Agent** 是 Action 的三种表达形态：JSON 结构化、可执行代码块、微调后每条动作一条消息。
- **Code Agent 有安全风险**：执行模型生成的代码 = 执行不可信输入，需沙箱与框架级防护（这是后面 smolagents 单元的重点）。

---

## 5. 面试表达：三句话 + 两个追问

**三句话版本**

1. Agent 是以 LLM 为推理内核、能够调用工具与环境交互、并根据观察结果迭代直至达成目标的**系统**；LLM 是大脑，工具是身体。
2. 它和直接调用 LLM 的本质区别是**控制流归属**：前者由模型决定下一步（分支、继续、终止），后者由代码写死；并且 Agent 把工具结果作为 Observation 回灌上下文，形成闭环。
3. 代价是延迟、成本和不确定性，所以简单确定性任务应退回单次调用或 Router/Tool-caller 这类弱 agentic 形态。

**追问 1：LLM 不会调用工具，那「工具调用」到底谁做的？**
→ 模型只生成表示调用的文本（JSON 或代码）。Agent 运行时用 stop-and-parse 截断并解析，代为执行，再把结果作为新消息追加，重新请求模型。用户看到的是「模型直接用工具」，实际是 runtime 在后台完成。

**追问 2：为什么 Agent 会不稳定？**
→ 因为闭环里每一步都是模型决策，误差会级联：工具描述不清 → 选错工具 → 错误 Observation 被当成事实 → 后续推理全偏。对应工程手段：工具契约（名称/描述/类型）严格化、限制步数、工具级单测、轨迹评估与可观测性。

---

## 6. 自测题

先自己答，再展开答案。

**Q1（概念）** 用一句话定义 Agent，并指出它由哪两部分组成。

**Q2（判断）** 「只要在 prompt 里告诉模型有哪些工具，它就是一个 Agent。」对还是错？为什么？

**Q3（辨析）** Action 和 Tool 的区别是什么？

**Q4（读代码）** 下面这段属于 agency 谱系的哪一级？为什么？

```java
String out = llm.chat(prompt);
if (out.contains("REFUND")) refundService.refund(orderId);
else supportService.reply(orderId);
```

**Q5（对比）** 列出至少三个「直接调用 LLM」与「Agent」的工程差异，并说明各自的典型失败模式。

**Q6（设计）** 产品要做一个「按自然语言查询内部订单系统并回答」的助手。你会直接调 LLM、用 Router，还是做完整 Agent？说明判断依据。

<details>
<summary>参考答案</summary>

**A1** Agent 是一个利用 AI 模型与环境交互以达成用户定义目标的系统，由**大脑（AI 模型，负责推理规划）**和**身体（能力与工具，决定可行动范围）**两部分组成。

**A2** 错。工具只是「身体」，还需要 runtime 去解析模型输出的动作、真正执行、并把 Observation 回灌形成闭环。只有工具描述而没有执行与回灌，模型仍然只能生成文本。此外，若控制流仍全由代码写死（☆☆☆/★☆☆），也谈不上 Agent。

**A3** Tool 是被赋予 LLM 的能力/函数（有名称、描述、参数与类型、返回值）；Action 是 Agent 为推进目标而采取的一次具体操作，可能组合多个 Tool。Tool 是「能做什么」，Action 是「这次做了什么」。

**A4** ★☆☆ Router。模型输出只决定走哪条分支，既不决定调用哪个函数并传参（★★☆），也不掌握循环的继续/终止（★★★）。

**A5** 参考：控制流归属（代码 vs 模型）、交互次数（1 次 vs N 次）、能否读写外部系统（否 vs 是）、错误恢复（无 vs 有）、成本延迟（可预测 vs 随步数增长）、可复现性（较高 vs 较低）。失败模式：前者为幻觉/知识过期；后者为死循环、工具误用、错误级联、prompt injection、成本失控。

**A6** 若查询模式有限且结果需强一致、低延迟 → **Router 或 Tool caller**（让模型只做意图识别与参数抽取，SQL/API 调用由代码控制，可审计）。若查询开放、需要多步探索（先查订单再查物流再比对政策）→ **完整 Agent**，并加步数上限、只读权限、结果校验。判断依据可归纳为三点：**步骤是否可预先枚举、错误代价、延迟与成本预算**。

</details>

---

## 7. 关键术语中英对照

| 英文 | 中文 | 一句话解释 |
| --- | --- | --- |
| Agent | 智能体 | 以 AI 模型为大脑、能与环境交互达成目标的系统 |
| Agency | 能动性 | 与环境交互并按结果调整行为的能力；是程度而非布尔值 |
| LLM (Large Language Model) | 大语言模型 | 以「预测下一个 token」为核心任务的模型 |
| Token | 词元 | 模型处理的最小文本单位，常为子词 |
| Autoregressive | 自回归 | 本轮输出作为下轮输入，逐 token 生成 |
| EOS (End Of Sequence) | 序列结束符 | 模型停止生成的特殊 token（各厂商不同） |
| Context Length | 上下文长度 | 模型单次能处理的最大 token 数，即注意力跨度 |
| Prompt | 提示词 | 喂给模型的输入序列 |
| System Prompt / System Message | 系统提示 / 系统消息 | 持续生效的行为指令，Agent 中通常承载工具说明与循环规则 |
| Chat Template | 聊天模板 | 把 messages 列表渲染成模型所需 prompt 字符串的规则（常为 Jinja2） |
| Special Token | 特殊 token | 标记消息/轮次起止的专用 token |
| Tool | 工具 | 赋予 LLM 的函数能力：名称 + 描述 + 参数类型 + 返回值 |
| Action | 动作 | Agent 为推进目标执行的一次操作，可组合多个工具 |
| Observation | 观察 | 工具执行后返回给 Agent 的反馈，被追加进上下文 |
| Thought | 思考 | Agent 的内部推理与规划 |
| ReAct | 推理+行动 | Thought→Action→Observation 交替的提示范式 |
| Chain-of-Thought (CoT) | 思维链 | 让模型逐步推理后再作答的提示技巧，不调用工具 |
| Stop and Parse | 停止并解析 | 动作描述完整后停止生成，由外部解析器解析执行 |
| Function Calling | 函数调用 | 模型输出结构化调用请求的机制（JSON Agent 的微调子类） |
| Code Agent | 代码智能体 | 以可执行代码块表达动作的 Agent |
| Hallucination | 幻觉 | 模型生成看似合理但事实错误的内容 |
| Prompt Injection | 提示注入 | 通过工具输出/外部内容劫持模型指令的攻击 |
| MCP (Model Context Protocol) | 模型上下文协议 | 标准化「向 LLM 提供工具」的开放协议 |

---

## 8. 知识地图与复习路径

```text
什么是 Agent
├── 定义：系统 = 大脑(LLM) + 身体(Tools)，为达成用户目标而与环境交互
├── LLM 的角色：只输出文本；负责理解 / 规划 / 决定下一步
├── 边界：不执行工具、不记忆、知识有截止 → 需要 Tools 与回灌
├── 与直接调用的区别：控制流归属 + Observation 闭环
├── 运行机制：Thought → Action(JSON/Code) → Observation → 循环
│   ├── Thought：规划/分析/决策（CoT）
│   ├── Action：stop & parse
│   └── Observation：追加进上下文，驱动纠错
└── 程度问题：☆☆☆ 处理器 → ★☆☆ Router → ★★☆ Tool caller → ★★★ Multi-step / Multi-Agent
```

**建议阅读顺序（均在 `units/en/unit1/`）**

| 顺序 | 文件 | 读它的目的 |
| --- | --- | --- |
| 1 | [introduction.mdx](units/en/unit1/introduction.mdx) | 全局地图：本单元要解决什么 |
| 2 | [what-are-agents.mdx](units/en/unit1/what-are-agents.mdx) | 定义、大脑/身体、agency 谱系 ⭐核心 |
| 3 | [quiz1.mdx](units/en/unit1/quiz1.mdx) | 6 题即时自检 |
| 4 | [what-are-llms.mdx](units/en/unit1/what-are-llms.mdx) | token、自回归、EOS、context length |
| 5 | [messages-and-special-tokens.mdx](units/en/unit1/messages-and-special-tokens.mdx) | 「模型不记忆」与 chat template |
| 6 | [tools.mdx](units/en/unit1/tools.mdx) | 工具契约四要素、system prompt 注入、MCP |
| 7 | [agent-steps-and-structure.mdx](units/en/unit1/agent-steps-and-structure.mdx) | 天气 Agent 完整走一遍 ⭐核心 |
| 8 | [thoughts.mdx](units/en/unit1/thoughts.mdx) | ReAct vs CoT |
| 9 | [actions.mdx](units/en/unit1/actions.mdx) | stop-and-parse、JSON/Code/Function-calling |
| 10 | [observations.mdx](units/en/unit1/observations.mdx) | Observation 如何追加与驱动纠错 |
| 11 | [dummy-agent-library.mdx](units/en/unit1/dummy-agent-library.mdx) | 手写一个最小 agent loop（不看框架） |
| 12 | [tutorial.mdx](units/en/unit1/tutorial.mdx) | 用 smolagents 构建 Alfred 并发布到 Spaces |

**下一课预告**：把上面第 4–10 节拆开细讲——LLM 的 token/自回归到底如何影响 Agent 的上下文管理，以及如何用 30 行代码手写一个不依赖框架的 agent loop（对应 `dummy-agent-library.mdx`）。

---

## 附：本文与源稿的对应关系

- 定义、大脑/身体、agency 谱系、任务示例：`units/en/unit1/what-are-agents.mdx`
- LLM 原理、token、自回归、EOS、context length：`units/en/unit1/what-are-llms.mdx`
- 消息系统、chat template、「模型不记忆」：`units/en/unit1/messages-and-special-tokens.mdx`
- 工具契约、system prompt 注入、MCP：`units/en/unit1/tools.mdx`
- 循环机制与天气案例：`units/en/unit1/agent-steps-and-structure.mdx`、`thoughts.mdx`、`actions.mdx`、`observations.mdx`
- 自测题风格参考：`units/en/unit1/quiz1.mdx`

> 说明：第 1、3 节中的 Java 类比、代码对照、「何时不该用 Agent」的工程判断，以及第 5 节的面试表达，均为讲师基于源稿的补充，不是课程原文；概念与定义严格遵循 `units/en` 源稿。
