# 第三课：ReAct 循环与上下文工程

> 面向：有 8 年 Java 经验、正在转向 AI Native 的学习者  
> 课程依据：`agents-course` 仓库 `units/en/unit1` 的 ReAct 部分 + `units/en/unit2/smolagents`  
> 源码走读：`smolagents 1.26.0`（方法名以你实际安装版本为准）  
> 一句话总结：**ReAct 是一个“带工具的无状态 while 循环”；上下文工程是“每一轮把哪些日志投影进窗口”的预算与保留策略。**

---

## 0. 结论先行

1. **ReAct = Thought → Action → Observation 的显式循环**，直到出现终止信号或预算耗尽。它不是一个新模型，而是一种“提示词模式 + Agent 运行时”的组合。
2. **LLM 是无状态的**。它不会“记住”上一轮；每一轮都要把 system prompt、任务、历史轨迹重新拼成一个完整 prompt 再喂进去。课程原文说得很直接：*“The model does not ‘remember’ the conversation: it reads it in full every time.”*
3. **Memory 不等于 Context**。Memory 是框架维护的完整事件日志（append-only log）；Context 是每一轮从日志里“投影”出来、真正发给模型的那部分 token。上下文工程的核心，就是设计这个投影函数。
4. **Thought 和 Action 由模型生成，Observation 必须由框架注入**。如果让模型自己写 Observation，它就会“自导自演”，产生幻觉。`stop sequence` 就是防止这件事的协议分隔符。
5. **上下文管理有三种基本动作**：截断（truncate，同内容变短）、压缩（summarize/compress，改写成更短的表示）、淘汰（evict，丢掉整条）。另外还有第四种更工程化的动作：外部化（externalize，把大结果放到变量/文件/向量库，上下文只留指针和摘要）。
6. **停止条件必须“可判定”**：`final_answer` 终止工具、`max_steps` 硬预算、`final_answer_checks` 输出校验、`interrupt` 外部取消。不要依赖模型说“我做完了”这种自然语言信号。
7. **错误处理在 Agent 里主要是上下文工程**：可恢复错误会被序列化成一条 error observation 写回上下文，让模型下一轮自我纠正；不可恢复错误（如模型生成失败）才直接抛出。这相当于“把异常日志变成模型能读懂的训练信号”。
8. **smolagents 的 `MultiStepAgent` 就是这套循环的工程化**：`run()` → `_run_stream()` → `_step_stream()` → `ActionStep` → `AgentMemory` → `write_memory_to_messages()`。`CodeAgent` 用代码作为 Action，变量留在 Python executor 里，天然适合把大结果外置到上下文之外。

---

## 1. 先建立心智模型：一个 Java 开发者熟悉的循环

### 1.1 用 Java 类比

| ReAct 概念 | Java 类比 | 关键点 |
|---|---|---|
| Agent 运行时 | `while (!done && step < maxSteps)` | 控制流由“模型输出 + 框架判断”共同决定 |
| LLM | 一个无状态远程服务 | 每次调用都要传完整入参，服务端不保存你的会话 |
| Memory | `List<Event>` 只追加日志 | 完整轨迹，用于审计、回放、恢复 |
| Context | 每轮 `render(memory)` 生成的 DTO | 真正发给模型的 token 视图 |
| Thought | 模型输出里的自然语言推理 | 帮助模型拆解问题、保持连贯 |
| Action | 一次工具调用 / 一段可执行代码 | 必须是结构化、可解析的 |
| Observation | 工具返回值 / 执行日志 / 异常 | 必须来自环境，不能由模型编造 |
| `ActionStep` | 一条事务日志 / 命令记录 | 包含输入、输出、错误、耗时、token |
| `stop sequence` | 协议分隔符 / 消息边界 | 让模型在 Action 结束后立刻停住 |
| `final_answer` | 终止哨兵（sentinel） | 显式告诉框架“可以退出循环了” |
| `max_steps` | 熔断器 / 超时预算 | 防止无限循环和成本失控 |

课程里有一张“Agency 光谱”表，把多步 Agent 精确定义为：

> `while llm_should_continue(): execute_next_step()`

这句话几乎就是本课的全部骨架。区别只在于：`llm_should_continue()` 不是模型随便说“继续”，而是由**终止工具/终止标记 + 步数预算 + 校验器**共同决定。

课程锚点：[unit1/what-are-agents.mdx](../units/en/unit1/what-are-agents.mdx)

### 1.2 最重要的区分：Memory vs Context

很多初学者会把“Agent 的记忆”理解成模型内部有一个不断增长的记忆。不是的。

```text
AgentMemory（完整日志，可能很长）
├── SystemPromptStep        system prompt
├── TaskStep                用户任务
├── ActionStep #1           assistant thought + action / tool_call / observation
├── ActionStep #2           ...
├── PlanningStep            计划（可选）
└── ActionStep #N           ...

                │  write_memory_to_messages()：投影/渲染
                ▼

Context（这一轮真正发给模型的 chat messages）
[system] + [user task] + [assistant action 1] + [tool observation 1] + ...
```

- **Memory 是“事实源”**：完整、可回放、可审计。
- **Context 是“视图”**：受窗口大小、成本、延迟、相关性影响，必须有取舍。
- 所谓“上下文工程”，就是决定这个视图怎么生成：**选什么、怎么排、留多少、什么时候刷新**。

课程原文也强调 Observation 会被“追加到 prompt 的末尾”，作为下一轮的额外上下文：

> “This observation is then added to the prompt as additional context.”

课程锚点：[unit1/agent-steps-and-structure.mdx](../units/en/unit1/agent-steps-and-structure.mdx)、[unit1/observations.mdx](../units/en/unit1/observations.mdx)

---

## 2. Thought / Action / Observation 如何组装进上下文

### 2.1 三类内容，三种来源

| 内容 | 谁产生 | 在上下文中的形态 | 是否进入下一轮 |
|---|---|---|---|
| **System prompt** | 开发者/框架 | `system` 消息：角色、工具说明、输出格式、循环规则 | 每轮都在，通常固定 |
| **Task** | 用户 | `user` 消息：`New task:\n...` | 每轮都在，通常固定 |
| **Thought** | LLM | `assistant` 消息里的自然语言部分 | 是，作为历史推理 |
| **Action** | LLM | `assistant` 里的代码块，或结构化的 `tool_call` | 是，既用于审计，也用于让模型知道自己做过什么 |
| **Observation** | 工具/执行器/环境 | `tool_response` 消息：`Observation:\n...` | 是，作为事实反馈 |
| **Error** | 框架捕获的异常 | `tool_response` 消息：`Error:\n... Now let's retry...` | 是，作为负样本提醒模型别重犯 |
| **Plan**（可选） | LLM/规划器 | `assistant` 计划 + `user` “按计划执行” | 是，直到下一次计划更新 |

一个关键工程细节：在 `CodeAgent` 的 `ActionStep.to_messages()` 里，**Action 可能出现两次**——一次是 assistant 的原始输出（含 Thought + 代码），一次是结构化的 `tool_call` 记录。这样做是为了兼容不同模型的 chat template，也方便审计和回放。代价是 token 变多，所以长轨迹里更要注意预算。

### 2.2 组装顺序：一条“事件流”

以 Alfred 查天气为例，上下文大致长这样：

````python
[
    {"role": "system", "content": "You are Alfred... Tools: get_weather... "
                                  "Always use Thought/Action/Observation format..."},
    {"role": "user", "content": "New task:\nWhat's the current weather in New York?"},

    # 第 1 轮
    {"role": "assistant", "content": "Thought: I need to call get_weather for New York.\n"
                                     "Action:\n```python\nprint(get_weather('New York'))\n```"},
    {"role": "tool_call", "content": "Calling tools:\n[{'name': 'python_interpreter', ...}]"},
    {"role": "tool_response", "content": "Observation:\nExecution logs:\n"
                                         "partly cloudy, 15C, 60% humidity"},

    # 第 2 轮
    {"role": "assistant", "content": "Thought: I have the data now.\n"
                                     "Action:\n```python\nfinal_answer('...')\n```"},
]
````

> `tool_call` / `tool_response` 是 `smolagents` 的内部角色名；经过不同模型的适配层，会被映射成各家 API 的 tool/assistant 消息格式。

### 2.3 最小循环：把“组装”写成代码

下面这段是**框架无关**的最小 ReAct 循环。它不依赖任何模型 SDK，重点看上下文是怎么增长的：

```python
SYSTEM = """You are a weather agent.
Tools: get_weather(city)
Format:
Thought: ...
Action: {"tool": "...", "args": {...}}
When done:
Thought: I now know the final answer
Final Answer: ...
"""

messages = [
    {"role": "system", "content": SYSTEM},
    {"role": "user", "content": "What's the weather in New York?"},
]

for step in range(1, max_steps + 1):
    # 1) 每轮都把完整 messages 发给模型；模型本身无状态
    output = llm(messages, stop=["Observation:"])

    # 2) 解析 Action；解析失败就走错误恢复
    action = parse_action(output)

    # 3) 框架执行工具，拿到真实 Observation
    observation = execute(action)

    # 4) 把 assistant 输出和 observation 追加进日志
    messages.append({"role": "assistant", "content": output})
    messages.append({"role": "user", "content": f"Observation: {observation}"})

    # 5) 本轮结束前做上下文管理（截断/压缩/淘汰）
    messages = manage_context(messages)

    # 6) 终止判断必须显式
    if is_final_answer(output):
        return parse_final_answer(output)

# 7) 预算耗尽：强制模型基于现有轨迹给出最佳答案
return force_final_answer(messages)
```

这段代码里有三个“不能省”：

1. **`stop=["Observation:"]`**：否则模型会自己编造 Observation，甚至直接编造 Final Answer。
2. **`observation = execute(action)`**：Observation 必须来自真实环境。
3. **`manage_context(messages)`**：否则上下文会线性增长，成本和时间呈二次方增长。

### 2.4 为什么 stop sequence 是 ReAct 的“协议边界”

课程里有一个非常经典的翻车示例：如果不设置停止符，模型会输出：

```text
Thought: To answer the question, I need to get the current weather in London.
Action:
{ "action": "get_weather", "action_input": {"location": "London"} }
Observation: The current weather in London is partly cloudy...
Thought: I now know the final answer.
Final Answer: ...
```

注意：这里的 Observation 是**模型自己编的**，不是工具返回的。课程原文的点评是：

> “At this point, the model is hallucinating, because it's producing a fabricated ‘Observation’...”

解决方法就是让模型在 `Observation:` 之前停住：

```python
output = client.chat.completions.create(
    messages=messages,
    max_tokens=150,
    stop=["Observation:"],
)
```

框架拿到这段输出后，自己执行 `get_weather('London')`，再把真实结果拼接成 Observation，继续下一轮。这就是 **stop and parse**：

1. 模型按约定格式生成 Action；
2. 模型在 Action 结束后停止生成；
3. 外部解析器解析 Action，执行工具，追加 Observation。

课程锚点：[unit1/dummy-agent-library.mdx](../units/en/unit1/dummy-agent-library.mdx)、[unit1/actions.mdx](../units/en/unit1/actions.mdx)

### 2.5 Thought 是必须的吗？

不总是。

- 对于**文本生成型** Agent，Thought 帮助模型拆解问题、保持计划连贯，通常需要。
- 对于**原生 function-calling** 模型，工具调用本身已经是结构化的，Thought 可以是可选的；模型可以直接给出 `tool_calls`。
- 对于 **DeepSeek R1 / OpenAI o1** 这类“训练级 thinking”模型，推理过程由模型内部特殊 token 管理，和 ReAct/CoT 这种“提示词级”技巧不是一回事。

课程把三者关系讲得很清楚：

| 特性 | Chain-of-Thought (CoT) | ReAct |
|---|---|---|
| 逐步推理 | ✅ | ✅ |
| 外部工具 | ❌ | ✅（Action + Observation） |
| 适用场景 | 逻辑、数学、纯内部任务 | 信息检索、动态多步任务 |

课程锚点：[unit1/thoughts.mdx](../units/en/unit1/thoughts.mdx)

### 2.6 组装层的工程要点

- **System prompt 要包含三件事**：Agent 的行为约束、工具清单与参数说明、输出格式（Thought/Action/Observation 的分隔规则）。
- **Chat template 不是“可选项”**：不同模型用不同的 special tokens；同一组 messages 在 SmolLM2 和 Llama 3.2 下会被渲染成不同字符串。`apply_chat_template()` 负责这件事。
- **Observation 要结构化**：不要只返回一大坨原始文本；至少区分“成功/失败”“关键结果”“原始数据位置”。
- **不要依赖模型的“隐式记忆”**：多轮对话在 API 层是每次重发；所谓“记住”只是历史消息被重新拼接。

课程锚点：[unit1/messages-and-special-tokens.mdx](../units/en/unit1/messages-and-special-tokens.mdx)

---

## 3. 上下文窗口管理：截断、压缩、保留策略

### 3.1 为什么它是 Agent 的核心矛盾？

假设 system + task 大小为 `S`，每步新增的 Thought/Action/Observation 大小为 `s`。第 `k` 步的输入大约是：

```text
S + (k - 1) * s
```

跑 `N` 步，总输入 token 大约是：

```text
N * S + s * N * (N - 1) / 2  =  O(N²)
```

这就是为什么“多步 Agent 越跑越慢、越跑越贵”。用 Java 类比：在循环里做 `String +=`，每一步都复制前面所有内容；正确做法是 `StringBuilder` 或“只保留摘要”。

更麻烦的是**质量**问题：

- 无关历史会稀释当前决策信号（lost in the middle）；
- 超长工具输出会淹没任务约束；
- 旧的错误/成功经验如果格式不好，会误导模型；
- 图片、网页、表格等大对象会迅速吃满窗口。

所以上下文管理不是“优化”，而是 Agent 运行时的一等公民。

### 3.2 先算预算，再谈策略

一个实用的预算公式：

```text
可用输入预算 = 模型上下文窗口
             - 输出预留（通常 20% ~ 30%）
             - system prompt
             - 当前任务与约束
             - 安全余量（tokenizer 误差、工具返回波动）
```

粗略估算：

- 英文：约 `4 chars ≈ 1 token`
- 中文：约 `1 char ≈ 1 token`
- 代码/JSON：通常比自然语言更“吃 token”

> 注意：`max_steps` 是**步数预算**，不是 token 预算。生产环境要同时设置 `max_steps`、输入 token 上限、输出 token 上限、超时和成本上限。

### 3.3 四种基本动作：Pin / Summarize / Evict / Externalize

| 动作 | 做什么 | 适合对象 | 风险 |
|---|---|---|---|
| **Pin（固定）** | 永不淘汰 | system prompt、任务、硬约束、未解决的错误 | 占固定预算 |
| **Summarize（压缩）** | 改写成更短的表示 | 旧的成功步骤、长网页、长日志 | 摘要可能丢关键细节 |
| **Evict（淘汰）** | 整条丢弃 | 过期图片、重复观察、已完成且无关的步骤 | 可能丢掉后续需要的证据 |
| **Externalize（外部化）** | 大结果放外部，上下文留指针 | DataFrame、文件、网页全文、向量库检索结果 | 需要可靠的取回机制 |

一个很好用的“结构化摘要”模板：

```text
step 3 | tool: web_search | args: "Batman filming locations"
result: 找到 12 个候选地点；已保存到 locations.csv
key_facts: Gotham 坐标 (40.7128, -74.0060)；最远地点 19.99h
artifacts: locations.csv (rows=12), map.html
```

这比“把整段网页截断”更可靠，因为它保留了**下一步决策需要的最小事实**。

### 3.4 截断（Truncation）：最便宜，但最容易误伤

截断是“同一条内容，只保留一部分字符”。常见策略：

- **头尾保留**：保留开头和结尾，中间用标记代替。适合日志、文档。
- **只留尾部**：适合“最新输出最重要”的流式日志。
- **只留头部**：适合“表头/字段定义最重要”的表格。
- **按结构截断**：JSON 只保留前 K 条、网页只保留正文、代码只保留函数签名。

`smolagents` 的内部实现就是一个典型的“头尾保留”：

```python
def truncate_content(content: str, max_length: int = 20000) -> str:
    if len(content) <= max_length:
        return content
    return (
        content[: max_length // 2]
        + f"\n..._This content has been truncated to stay below {max_length} characters_...\n"
        + content[-max_length // 2 :]
    )
```

它在 `CodeAgent` 里用于截断“代码执行的最后输出”；`local_python_executor` 也会对 `print` 日志做类似限制。网页抓取工具则有自己的 `max_output_length`（例如 40000 字符）。

**截断的实践建议**：

1. 优先在**工具层**截断，而不是在消息层硬切。让工具返回“摘要 + 原始数据指针”，比事后切字符串更可控。
2. 截断要保留**结构信息**：字段名、行数、错误码、URL、文件路径。
3. 不要把 `tool_call` 和对应的 `tool_response` 拆开；按 **step 边界**裁剪，而不是按 message 条数硬切。
4. 截断前先做 **PII/secret redaction**，避免把敏感信息发给模型。

### 3.5 压缩（Compression）：让历史“变短但仍有信息”

压缩不是简单截断，而是**改变表示**。常见做法：

1. **抽取式摘要**：从旧 observation 里抽关键行（错误码、数字、URL、结论）。
2. **生成式摘要**：让一个小模型/同一个模型把旧步骤改写成 2~3 句话。
3. **结构化状态**：把轨迹压缩成 `{goal, facts, artifacts, open_questions, errors}`。
4. **计划替换**：用最新计划覆盖旧计划，旧计划只保留一行“已废弃”。
5. **去重**：相同工具、相同参数的重复 observation 只保留一份。

`smolagents` 里有一个很值得注意的压缩机制：`write_memory_to_messages(summary_mode=True)`。

- `SystemPromptStep` 在 `summary_mode` 下返回空；
- `PlanningStep` 返回空；
- `ActionStep` 只保留 `tool_calls + observations + error`，**丢掉 assistant 的原始 `model_output`**。

它被用在“更新计划”的场景：让规划器只看到“做过什么、结果是什么”，而不被之前的计划文本和冗长推理干扰。这是一个非常典型的“按用途投影”的例子：**同一份 memory，不同任务看不同的视图**。

### 3.6 保留策略：什么该留，什么该丢

一个可落地的默认策略：

| 内容 | 策略 | 理由 |
|---|---|---|
| System prompt | **Pin，永不淘汰** | 行为约束、工具说明、输出格式 |
| 当前任务与硬约束 | **Pin** | 防止跑偏 |
| 最近 4~6 个 ActionStep | **全量保留** | 当前决策最相关 |
| 更早的成功步骤 | **结构化摘要**（每条 ≤ 200 字） | 保留事实，丢掉冗长推理 |
| 错误/异常 | **未解决前全量保留**；解决后摘要 | 错误是负样本，避免重犯 |
| 大工具输出 | **外部化**：变量/文件/对象存储 + 摘要 + 指针 | 控制 token |
| 图片/截图 | **只留最近 1~2 张** | 视觉 token 很贵 |
| 旧计划 | **只留最新计划** | 旧计划会干扰当前决策 |
| 重复 observation | **按哈希去重** | 避免同义重复 |
| 敏感信息 | **永不进入上下文**（脱敏/隔离） | 安全与合规 |

课程里有一个真实的“淘汰策略”示例：vision agent 在每步结束时，通过 `step_callback` 把**两步之前**的截图清空，只保留最新截图，避免视觉 token 爆炸：

```python
def save_screenshot(step_log: ActionStep, agent: CodeAgent) -> None:
    current_step = step_log.step_number
    for old_step in agent.logs:
        if isinstance(old_step, ActionStep) and old_step.step_number <= current_step - 2:
            old_step.observations_images = None
    # ... 保存当前截图 ...
```

这段代码同时说明了一个重要设计点：**上下文管理可以放在 step callback 里做**，不必改框架源码。

> 版本提示：课程示例使用的是旧版 `agent.logs`；在 `smolagents 1.26.0` 中对应 `agent.memory.steps`。本文下面的自定义示例使用新名字。

课程锚点：[unit2/smolagents/vision_agents.mdx](../units/en/unit2/smolagents/vision_agents.mdx)

### 3.7 smolagents 的现状：哪些是内置的，哪些要自己做

截至 `smolagents 1.26.0`，`MultiStepAgent.write_memory_to_messages()` 默认是**全量投影**：把 `memory.steps` 里的每一步都转成消息，并没有自动的滑动窗口或 token 级裁剪。

内置的“上下文管理”主要是这些：

| 机制 | 作用 | 位置 |
|---|---|---|
| `truncate_content()` | 单条代码输出头尾截断，默认 20000 字符 | `smolagents.utils` |
| 工具级 `max_output_length` | 网页等工具的输出上限 | `default_tools.py` |
| `summary_mode` | 规划更新时只保留 action + observation | `ActionStep.to_messages()` |
| `planning_interval` | 控制计划步骤的频率，避免每步都规划 | `_run_stream()` |
| `max_steps` | 步数硬预算 | `__init__` / `run()` |
| `step_callbacks` | 自定义裁剪、截图清理、指标统计 | `_finalize_step()` |
| `run(reset=True)` | 任务级清空 memory，保留 system prompt | `run()` |

**没有内置的**：自动摘要、滑动窗口、向量记忆、token 预算器、按重要性淘汰。这些需要你自己实现，通常有三种方式：

1. **在 `step_callbacks` 里裁剪**：最简单，适合“只保留最近 N 步”“清空旧图片”。
2. **继承 `MultiStepAgent` / 覆盖 `write_memory_to_messages()`**：最灵活，适合按用途生成不同视图。
3. **引入外部记忆**：把完整轨迹写入文件/数据库/向量库，上下文只放检索结果和摘要；课程 Unit 2.1 的 Retrieval Agents 就是这条路。

一个最小自定义保留策略示例：

```python
from smolagents.memory import ActionStep

def compact_old_steps(step, agent):
    """每步结束时，把 4 步以前的成功 observation 压缩成一行。"""
    if not isinstance(step, ActionStep) or step.step_number <= 4:
        return

    cutoff = step.step_number - 4
    for old in agent.memory.steps:
        if not isinstance(old, ActionStep) or old.step_number > cutoff:
            continue
        if old.error is not None:
            continue  # 错误保留，别压缩掉负样本
        if old.observations and len(old.observations) > 300:
            old.observations = old.observations[:300] + "\n...[compacted]"
```

> 注意：`step_callbacks` 在每个 step 结束时调用，此时当前 step 还没被 append 到 `memory.steps`；这是修改旧步骤的好时机。不要在消息层面随意切，否则容易拆散 `tool_call` / `tool_response` 对。

### 3.8 上下文管理的反模式

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| 只保留最近一条 observation | 模型忘了任务、约束和之前的证据 | Pin system + task，保留最近 K 步，旧步骤摘要 |
| 把整段网页/日志塞进上下文 | token 爆炸、关键信息被淹没 | 工具层返回摘要 + 指针，原文外部化 |
| 按 message 条数硬切 | 拆散 tool_call/tool_response，模型报错或胡编 | 按 step 边界裁剪 |
| 摘要掉错误信息 | 模型重复犯同一个错 | 错误全量保留到解决为止 |
| 每步都重新规划 | 计划文本反复膨胀 | `planning_interval` + `summary_mode` |
| 把大 DataFrame 直接塞进 task | 输入 token 直接超窗 | 放 executor 变量/文件，上下文只留 `shape/head` |
| 不设输出预留 | 输入刚好卡满，模型没空间回答 | 预留 20%~30% 给输出 |

---

## 4. 多步循环：停止条件与错误处理

### 4.1 停止条件：必须是“可判定”的

| 停止条件 | 触发方式 | 框架行为 | 适用场景 |
|---|---|---|---|
| **正常完成** | 模型调用 `final_answer(...)` 或输出 `Final Answer:` | 解析终止信号，返回答案 | 绝大多数任务 |
| **步数耗尽** | `step_number > max_steps` | 调 `provide_final_answer()` 强制给答案，并记录 `AgentMaxStepsError` | 防止无限循环 |
| **输出校验失败** | `final_answer_checks` 里的函数抛异常 | 转成 error observation，让模型修正 | 格式/业务规则校验 |
| **外部中断** | `agent.interrupt()` | 下一轮检查到 `interrupt_switch`，抛 `AgentError("Agent interrupted.")` | 用户取消、服务下线 |
| **不可恢复异常** | 模型生成失败等 | 抛 `AgentGenerationError`，整个 run 失败 | API 故障、鉴权失败 |
| **可恢复异常** | 解析/执行/工具错误 | 写入 `ActionStep.error`，下一轮让模型重试 | 代码语法错误、参数错误、工具临时失败 |

关键点：**不要用“模型说完成了”作为唯一停止条件**。自然语言“Done”不可靠，既可能过早停止，也可能永远不停。ReAct 需要一个**结构化终止哨兵**：

- CodeAgent：代码里调用 `final_answer(result)`；
- ToolCallingAgent：调用 `final_answer` 工具；
- 纯文本 ReAct：输出精确的 `Final Answer:` 标记。

### 4.2 `max_steps` 到了，smolagents 怎么处理？

`MultiStepAgent._run_stream()` 的循环条件是：

```python
while not returned_final_answer and self.step_number <= max_steps:
    ...
```

当步数耗尽且没有拿到最终答案时：

```python
if not returned_final_answer and self.step_number == max_steps + 1:
    final_answer = self._handle_max_steps_reached(task)
```

`_handle_max_steps_reached()` 会做两件事：

1. 调用 `provide_final_answer(task)`：**换一个“必须现在回答”的 system prompt**，把现有 memory 重新投给模型，逼它基于已有信息给出最佳答案；
2. 创建一个带 `AgentMaxStepsError` 的 `ActionStep` 记录，作为“预算耗尽”的审计痕迹。

这意味着：

- `max_steps` 到了**不一定是崩溃**，框架会尽量给一个“best-effort answer”；
- 但如果你用 `return_full_result=True`，`RunResult.state` 会是 `"max_steps_error"`，你可以据此判断答案是否可信；
- `provide_final_answer()` 内部会捕获模型异常，返回一个“Error in generating final LLM output”的字符串，而不是再次抛出。

### 4.3 错误分类：哪些该重试，哪些该直接失败

| 异常 | 典型原因 | smolagents 行为 | 你的对策 |
|---|---|---|---|
| `AgentGenerationError` | 模型 API 报错、鉴权失败、上下文超窗 | **重新抛出**，run 失败 | 检查网络/密钥/模型；应用层重试或降级模型 |
| `AgentParsingError` | 代码块/JSON 解析失败 | 写入 `ActionStep.error`，下一轮重试 | 收紧格式说明；使用 structured outputs；检查 stop sequence |
| `AgentExecutionError` | 代码运行时报错、工具参数错误 | 写入 `ActionStep.error`，下一轮重试 | 沙箱、授权 import、工具参数校验、返回可读错误 |
| `AgentToolCallError` | 工具参数不合法 | 写入 error，下一轮重试 | 在工具 schema 里限制枚举/类型 |
| `AgentToolExecutionError` | 工具内部执行失败 | 写入 error，下一轮重试 | 工具幂等、超时、重试、熔断 |
| `AgentMaxStepsError` | 步数预算耗尽 | 强制最终答案 + 记录错误 | 提高预算、拆分任务、改进计划 |
| `AgentError`（通用） | 校验失败、主动中断 | 写入 error 或抛出 | `final_answer_checks`、人工介入 |

### 4.4 错误即上下文：Agent 的“异常处理”不一样

传统 Java 里，`catch` 之后你通常做三件事：记录日志、回滚、返回错误码。Agent 里多了一件更重要的事：**把异常变成模型能读懂的 observation，让下一轮模型自己修正**。

`smolagents` 的 `ActionStep.to_messages()` 会这样写错误：

```text
Error:
<异常信息>
Now let's retry: take care not to repeat previous errors!
If you have retried several times, try a completely different approach.
```

这相当于在上下文里放了一条“负样本 + 重试建议”。它不需要更新模型权重，就能实现一种轻量的“反思”（reflection）。

但要注意边界：

- **可恢复错误**才写回上下文；如果是 API 挂了，让模型重试没有意义。
- **重试要有上限**：`max_steps` 是总预算，不是重试预算；生产环境还应加“同一动作重复次数”检测。
- **错误信息要可操作**：包含错误类型、关键参数、期望格式、下一步建议；不要只写 `KeyError: 'x'`。
- **副作用工具要幂等**：否则“重试”可能重复下单、重复发邮件。对不可逆操作加人工确认。

### 4.5 一个带错误恢复的循环骨架

```python
for step in range(1, max_steps + 1):
    try:
        output = model.generate(context, stop=["Observation:"])
        action = parse_action(output)          # 可能抛 ParsingError
        observation = execute(action)          # 可能抛 ExecutionError
    except RecoverableError as e:
        # 关键：不是吞掉，而是写回上下文
        context.append({
            "role": "tool_response",
            "content": f"Error:\n{e}\nNow let's retry with a different approach.",
        })
        continue
    except FatalGenerationError:
        # 模型/网络/鉴权问题：重试无意义，直接失败
        raise

    context.append({"role": "assistant", "content": output})
    context.append({"role": "tool_response", "content": f"Observation:\n{observation}"})

    if is_final_answer(output):
        validate_final_answer(output)          # 失败则转成 error observation
        return parse_final_answer(output)

return force_final_answer(context)
```

这个骨架对应了 Agent 可靠性的四个支柱：**stop/parse 协议、错误 observation、bounded retries、max_steps**。

---

## 5. smolagents `MultiStepAgent` 走读

> 本节基于 `smolagents 1.26.0` 源码。课程 Unit 2.1 的描述与整体结构一致，但具体方法名可能随版本变化。

### 5.1 类关系

```text
MultiStepAgent（抽象基类）
├── CodeAgent            Action = Python 代码块
└── ToolCallingAgent     Action = 原生 tool_calls JSON

AgentMemory
├── system_prompt: SystemPromptStep
└── steps: list[TaskStep | ActionStep | PlanningStep]
```

课程原文的定义：

> “The main abstraction for agents in `smolagents` is a `MultiStepAgent`... `CodeAgent` is a special kind of `MultiStepAgent`.”

以及：

> “Each `MultiStepAgent` performs: One thought; One tool call and execution.”

课程锚点：[unit2/smolagents/code_agents.mdx](../units/en/unit2/smolagents/code_agents.mdx)、[unit2/smolagents/why_use_smolagents.mdx](../units/en/unit2/smolagents/why_use_smolagents.mdx)

### 5.2 生命周期：一张图看懂

```text
agent.run(task)
  │
  ├─ 设置 self.task
  ├─ 重建 SystemPromptStep
  ├─ reset? → memory.reset()（保留 system prompt）
  ├─ memory.steps.append(TaskStep(task))
  └─ _run_stream(task, max_steps)
        │
        └─ while not final and step <= max_steps:
              │
              ├─ [可选] planning_interval → _generate_planning_step()
              │     └─ PlanningStep → _finalize_step → memory.append
              │
              ├─ ActionStep(step_number, timing)
              ├─ _step_stream(action_step)
              │     ├─ write_memory_to_messages()   # memory → context
              │     ├─ model.generate(... stop_sequences=[...])
              │     ├─ parse action（代码 / tool_calls）
              │     ├─ execute action（python_executor / execute_tool_call）
              │     ├─ build observation
              │     └─ yield ActionOutput(is_final_answer=...)
              │
              ├─ 成功终止？→ returned_final_answer = True
              ├─ AgentError？→ action_step.error = e
              └─ finally: _finalize_step → memory.append → step_number += 1
        │
        ├─ 预算耗尽 → _handle_max_steps_reached()
        └─ FinalAnswerStep → run() 返回最后一个 output
```

### 5.3 关键方法/对象对照表

| 方法 / 对象 | 职责 | 对应 ReAct 阶段 |
|---|---|---|
| `run(task, stream=False, reset=True, max_steps=None)` | 初始化任务、memory、system prompt；调用 `_run_stream` | 循环入口 |
| `_run_stream(task, max_steps)` | `while` 循环、计划步骤、异常捕获、步数控制 | 循环控制 |
| `_step_stream(action_step)` | 抽象方法；子类实现“一次 Thought+Action+Observation” | 单步 |
| `step(action_step)` | 非流式包装：`list(self._step_stream(...))[-1]` | 单步 |
| `_generate_planning_step()` | 生成初始计划/更新计划 | 规划 |
| `write_memory_to_messages(summary_mode=False)` | 把 memory 投影成 chat messages | 上下文组装 |
| `model.generate(messages, stop_sequences=...)` | 调用 LLM | Thought/Action 生成 |
| `parse_code_blobs()` / `parse_tool_calls()` | 解析 Action | stop and parse |
| `python_executor(code)` / `execute_tool_call()` | 执行 Action | Action |
| `ActionStep` | 记录输入、输出、观察、错误、token、耗时 | 单步日志 |
| `_finalize_step()` | 记录结束时间、触发 `step_callbacks` | 步末钩子 |
| `_handle_max_steps_reached()` | 强制最终答案 + `AgentMaxStepsError` | 预算耗尽 |
| `provide_final_answer(task)` | 换 system prompt，基于现有 memory 逼出最终答案 | 兜底终止 |
| `FinalAnswerStep` | 终止输出 | 循环出口 |
| `AgentMemory` | `system_prompt` + `steps`；`reset/replay/get_succinct_steps` | 记忆 |

### 5.4 `CodeAgent._step_stream()` 逐步拆解

这是整节课最值得逐行读的方法。简化后的流程如下（保留关键语义）：

```python
def _step_stream(self, memory_step):
    # 1) 把完整 memory 投影成 messages
    memory_messages = self.write_memory_to_messages()
    input_messages = memory_messages.copy()
    memory_step.model_input_messages = input_messages   # 审计：这一轮到底发了什么

    # 2) 调模型；stop sequence 防止模型自写 Observation
    stop_sequences = ["Observation:", "Calling tools:"]
    chat_message = self.model.generate(input_messages, stop_sequences=stop_sequences)
    memory_step.model_output_message = chat_message
    output_text = chat_message.content
    memory_step.model_output = output_text
    memory_step.token_usage = chat_message.token_usage

    # 3) 从输出里解析代码块
    code_action = parse_code_blobs(output_text)
    code_action = fix_final_answer_code(code_action)
    memory_step.code_action = code_action

    # 4) 记录结构化 tool_call
    tool_call = ToolCall(name="python_interpreter", arguments=code_action, id="call_1")
    memory_step.tool_calls = [tool_call]

    # 5) 执行代码；异常转成 AgentExecutionError
    code_output = self.python_executor(code_action)

    # 6) 组装 observation：执行日志 + 最后输出（截断）
    observation = "Execution logs:\n" + code_output.logs
    observation += "Last output from code snippet:\n" + truncate_content(str(code_output.output))
    memory_step.observations = observation
    memory_step.action_output = code_output.output

    # 7) 是否是最终答案？由代码是否调用 final_answer() 决定
    yield ActionOutput(output=code_output.output, is_final_answer=code_output.is_final_answer)
```

几个容易忽略的细节：

1. **`model_input_messages` 被保存下来**：这让你可以精确回放“模型当时看到了什么”，是调试上下文问题的关键字段。代价是 memory 占用更大。
2. **stop sequence 不止一个**：除了 `Observation:`，还有 `Calling tools:` 和代码块的结束标记。不同 Agent 类型/模板会调整。
3. **`fix_final_answer_code()`**：如果模型写 `final_answer = ...`（变量赋值），会被改写成 `final_answer_variable = ...`，避免破坏 `final_answer()` 这个终止工具。
4. **`print` 是 CodeAgent 的“返回值”**：中间结果要靠 `print()`（或最后一个表达式）变成 observation；不 print，下一轮模型就看不到。
5. **`truncate_content()` 只截断最后输出**；`print` 日志在执行器内部也有上限。大结果应放在变量里，只 print 摘要。
6. **`ActionOutput.is_final_answer` 是终止信号**：不是自然语言判断，而是执行器检测到 `final_answer()` 调用。

### 5.5 `ActionStep`：一条完整的“事务日志”

`ActionStep` 的字段很能说明 Agent 运行时的关注点：

| 字段 | 含义 | 用途 |
|---|---|---|
| `step_number` | 第几步 | 预算、调试、回放 |
| `timing` | 开始/结束时间 | 延迟分析 |
| `model_input_messages` | 这一轮实际发给模型的消息 | 上下文审计 |
| `tool_calls` | 结构化工具调用 | 执行、审计 |
| `error` | 异常对象 | 错误恢复 |
| `model_output_message` | 模型原始消息 | 回放 |
| `model_output` | 文本输出（含 Thought） | 历史推理 |
| `code_action` | 解析出的代码 | CodeAgent 专用 |
| `observations` | 观察文本 | 下一轮上下文 |
| `observations_images` | 观察图片 | 视觉 Agent |
| `action_output` | 工具/代码的返回值 | 最终答案或中间结果 |
| `token_usage` | 输入/输出 token | 成本分析 |
| `is_final_answer` | 是否终止 | 循环控制 |

这张表也解释了为什么 Agent 调试不能只看最终答案：**真正要审的是每一步的 `model_input_messages` + `model_output` + `observations` + `error`**。

### 5.6 `AgentMemory` 与 `write_memory_to_messages()`

`AgentMemory` 在存储上只做两件事：

- 保存 `system_prompt`（`SystemPromptStep`）；
- 保存 `steps`（`TaskStep` / `ActionStep` / `PlanningStep`）。

`write_memory_to_messages()` 就是“投影函数”：

```python
def write_memory_to_messages(self, summary_mode=False):
    messages = self.memory.system_prompt.to_messages(summary_mode=summary_mode)
    for memory_step in self.memory.steps:
        messages.extend(memory_step.to_messages(summary_mode=summary_mode))
    return messages
```

每种 step 的 `to_messages()` 决定了自己在上下文中的样子：

- `SystemPromptStep`：`system` 消息；`summary_mode` 下为空。
- `TaskStep`：`user` 消息，`New task:\n...`；可带图片。
- `ActionStep`：assistant 输出 + tool_call + 图片 + observation + error。
- `PlanningStep`：assistant 计划 + user “按计划执行”；`summary_mode` 下为空。

这就是“同一份 memory，不同投影”的具体实现。你要做上下文工程，最直接的切入点就是**覆盖/组合这些 `to_messages()` 或 `write_memory_to_messages()`**。

### 5.7 `ToolCallingAgent` 的差异

`ToolCallingAgent` 复用同一套 `MultiStepAgent` 循环，差别只在 Action 的表示：

| 维度 | `CodeAgent` | `ToolCallingAgent` |
|---|---|---|
| Action 形式 | Python 代码块 | 原生 `tool_calls` JSON |
| 解析方式 | `parse_code_blobs()` | `parse_tool_calls()` |
| 执行方式 | `python_executor` | `execute_tool_call()` |
| 终止信号 | 代码调用 `final_answer()` | 调用 `final_answer` 工具 |
| 优点 | 表达力强、可组合、变量可复用 | 简单、贴近 OpenAI/Anthropic 原生接口 |
| 上下文效率 | 高：大结果可留在 executor 变量，只 print 摘要 | 较低：每次 tool 结果都要进消息 |
| 适用场景 | 复杂数据处理、多步计算 | 简单工具编排、无需变量处理 |

课程也明确指出：`smolagents` 以 `CodeAgent` 为主，因为代码 Action 通常表现更好；`ToolCallingAgent` 更适合简单系统。

课程锚点：[unit2/smolagents/tool_calling_agents.mdx](../units/en/unit2/smolagents/tool_calling_agents.mdx)、[unit2/smolagents/code_agents.mdx](../units/en/unit2/smolagents/code_agents.mdx)

### 5.8 一个重要的“上下文效率”洞察

`CodeAgent` 的 Python executor 会在 step 之间保留变量。也就是说：

```python
# step 1
df = load_big_dataframe()      # 大对象留在 executor
print(df.shape)                # 上下文只看到 (100000, 42)

# step 2
top10 = df.nlargest(10, "score")
print(top10[["name", "score"]])
```

模型在上下文里只看到 `shape` 和 `top10`，但完整 DataFrame 一直在 executor 的 state 里。这就是**外部化记忆**：上下文是“指针 + 摘要”，真正的大对象在外部。

这也带来一个坑：executor state 可能跨 step、甚至跨 `run()` 保留。生产环境要注意隔离、清理和内存泄漏；`CodeAgent` 提供了 `cleanup()` / context manager 来管理资源。

---

## 6. 最小可运行示例

### 6.1 从零实现一个 ReAct 循环（不依赖框架）

下面这段代码用“脚本化模型”演示循环结构，重点看上下文如何增长、如何压缩。你可以直接替换 `fake_llm` 为真实模型调用。

```python
import json

SYSTEM = """You are a weather agent.
Tools:
- get_weather(city: str) -> str

Always answer in this format:
Thought: ...
Action: {"tool": "get_weather", "args": {"city": "..."}}
When done:
Thought: I now know the final answer
Final Answer: ...
"""

def get_weather(city: str) -> str:
    return f"{city}: partly cloudy, 15C, 60% humidity"

def fake_llm(messages):
    """演示用：第一轮调用工具，看到 Observation 后给最终答案。"""
    last = messages[-1]["content"]
    if last.startswith("Observation:"):
        return ("Thought: I have the weather data now.\n"
                "Final Answer: New York is partly cloudy, 15C, 60% humidity.")
    return ('Thought: I need to call get_weather.\n'
            'Action: {"tool": "get_weather", "args": {"city": "New York"}}')

def manage_context(messages, max_chars=4000):
    """最小保留策略：system/task 固定；最近 4 条保留；更早的 observation 截断。"""
    system, task, *history = messages
    recent = history[-4:]
    older = history[:-4]
    compacted = []
    for msg in older:
        content = msg["content"]
        if msg["role"] == "user" and content.startswith("Observation:") and len(content) > 300:
            content = content[:300] + "\n...[compacted]"
        compacted.append({"role": msg["role"], "content": content})
    result = [system, task] + compacted + recent
    while sum(len(m["content"]) for m in result) > max_chars and len(result) > 4:
        # 按 step 成对丢弃，避免拆散 assistant 与 observation
        result.pop(2)
        result.pop(2)
    return result

messages = [
    {"role": "system", "content": SYSTEM},
    {"role": "user", "content": "What's the weather in New York?"},
]

for step in range(1, 6):
    output = fake_llm(messages)
    print(f"--- step {step} ---")
    print(output)

    if "Final Answer:" in output:
        print("DONE:", output.split("Final Answer:", 1)[1].strip())
        break

    action = json.loads(output.split("Action:", 1)[1].strip())
    observation = get_weather(**action["args"])

    messages.append({"role": "assistant", "content": output})
    messages.append({"role": "user", "content": f"Observation: {observation}"})
    messages = manage_context(messages)

    print(f"context messages={len(messages)}, chars={sum(len(m['content']) for m in messages)}")
```

这段代码对应了本课的所有核心机制：

- 无状态模型：每轮重发 `messages`；
- Action 解析：`json.loads`；
- Observation 注入：`get_weather()` 的返回值；
- 终止信号：`Final Answer:`；
- 上下文管理：`manage_context()`；
- 预算：`range(1, 6)`。

### 6.2 smolagents 版本

```python
from smolagents import CodeAgent, InferenceClientModel, tool

@tool
def get_weather(city: str) -> str:
    """Get the current weather for a city.

    Args:
        city: City name, e.g. "New York".
    """
    return "partly cloudy, 15C, 60% humidity"

agent = CodeAgent(
    tools=[get_weather],
    model=InferenceClientModel(model_id="Qwen/Qwen2.5-Coder-32B-Instruct"),
    max_steps=6,
)

answer = agent.run("What's the current weather in New York?")
print(answer)
```

运行后可以做两件事：

```python
# 1) 看 system prompt 里如何描述工具和循环格式
print(agent.system_prompt[:800])

# 2) 看每一步的“事务日志”
for step in agent.memory.steps:
    print(type(step).__name__, getattr(step, "step_number", "-"))
    print("  input messages:", len(getattr(step, "model_input_messages", []) or []))
    print("  observation:", (getattr(step, "observations", None) or "")[:120])
    print("  error:", type(getattr(step, "error", None)).__name__)
```

### 6.3 用 `step_callback` 观察上下文增长

```python
def log_context(step, agent):
    msgs = getattr(step, "model_input_messages", None)
    if not msgs:
        return
    chars = sum(len(str(m)) for m in msgs)
    print(f"[ctx] step={getattr(step, 'step_number', 'plan')} messages={len(msgs)} chars={chars}")

agent = CodeAgent(
    tools=[get_weather],
    model=InferenceClientModel(model_id="Qwen/Qwen2.5-Coder-32B-Instruct"),
    max_steps=6,
    step_callbacks=[log_context],
)
agent.run("What's the current weather in New York?")
```

你会看到 `chars` 随步数近似线性增长；如果是 10~20 步的任务，输入 token 总量会近似二次增长。这个观测就是你决定“何时开始压缩”的依据。

### 6.4 故意制造错误，观察错误如何进入上下文

把工具改成会抛异常：

```python
@tool
def get_weather(city: str) -> str:
    """Get the current weather for a city.

    Args:
        city: City name.
    """
    raise ValueError(f"unknown city: {city}")
```

运行后，在 `agent.memory.steps` 里找到 `ActionStep.error`，再看下一轮的 `model_input_messages`：你会看到类似 `Error:\n... Now let's retry...` 的 `tool_response`。这就是“错误即上下文”的直观证据。

---

## 7. 面试表达：把概念说成“工程判断”

| 面试问题 | 一句话答法 | 可展开的点 |
|---|---|---|
| ReAct 是什么？ | “ReAct 是 Reasoning + Acting 的提示词模式，工程上落成一个带工具的无状态 while 循环。” | Thought/Action/Observation、stop and parse、终止哨兵 |
| 为什么每轮要重发全部历史？ | “LLM 无状态，API 不会替你保存会话；历史就是上下文，必须每轮重建。” | chat template、token 成本、上下文工程 |
| 为什么 Observation 不能让模型自己写？ | “那会变成模型自导自演；Observation 必须是环境返回的事实。” | stop sequence、grounding、幻觉 |
| ReAct 和 CoT 的区别？ | “CoT 只在模型内部推理；ReAct 把推理和外部工具交替起来，用 observation 校正。” | 适用场景、工具调用、动态多步 |
| 上下文太长怎么办？ | “先算预算，再按 step 边界做 pin/summarize/evict/externalize；不要按 message 硬切。” | O(n²)、保留策略、摘要模板 |
| max_steps 到了怎么办？ | “框架应强制基于现有轨迹给 best-effort answer，并标记 max_steps_error；不是简单抛错。” | `provide_final_answer`、RunResult.state |
| 工具报错要不要重试？ | “先分类：可恢复错误写回 error observation 让模型修正；不可恢复的生成/鉴权错误直接失败。” | bounded retries、幂等、熔断 |
| CodeAgent 为什么上下文效率高？ | “代码变量留在 executor，上下文只放 print 摘要，大对象天然外部化。” | Python executor、state、安全沙箱 |
| 怎么评估上下文策略？ | “看任务成功率、平均步数、每任务 token/成本、P95 延迟、错误恢复率、超窗率。” | A/B 测试、trace、回归集 |

---

## 8. 自测题

### 8.1 概念题

1. 为什么说 ReAct 中的 LLM 是“无状态”的？每一轮上下文通常包含哪些部分？
2. Thought 和 Observation 分别由谁产生？如果让模型自己生成 Observation，会发生什么？
3. `stop sequence` 在 ReAct 中解决什么问题？请举一个没有它会出现的具体故障。
4. ReAct 与 Chain-of-Thought 的核心区别是什么？各自更适合什么任务？
5. 什么是“Memory 不等于 Context”？请用一句话解释两者的关系。
6. 上下文管理的三种基本动作是什么？分别适合处理什么内容？
7. 为什么“按 message 条数硬裁剪”可能出 bug？应该按什么边界裁剪？
8. `max_steps` 和 token 预算有什么区别？为什么两者都要设？
9. `AgentGenerationError` 和 `AgentParsingError` 的处理策略有什么不同？为什么？
10. `write_memory_to_messages(summary_mode=True)` 保留了什么、丢掉了什么？它通常用在哪里？
11. CodeAgent 如何把“大结果”留在上下文之外？这对 token 成本有什么影响？
12. 设计一个保留策略：任务、错误、旧的成功步骤、大工具输出、图片分别怎么处理？

<details>
<summary>参考答案（先自己做，再展开）</summary>

1. LLM 每次调用只读当前输入，不保存会话状态。上下文通常包含 system prompt、用户任务、历史 assistant 输出（Thought/Action）、历史 tool observation、错误信息和可选的计划。
2. Thought 由 LLM 生成；Observation 由工具/执行器/环境产生，由框架注入。如果让模型自己写 Observation，它会编造工具结果，导致幻觉和错误决策。
3. `stop sequence` 让模型在 Action 结束后立即停止，把控制权交回框架，防止模型继续编造 Observation/Final Answer。没有它，模型可能输出“Observation: 天气晴朗”并直接给出最终答案，而实际上工具从未被调用。
4. CoT 只做内部逐步推理，不调用外部工具；ReAct 在推理中交替执行 Action 并接收 Observation，适合信息检索和动态多步任务。CoT 更适合纯逻辑/数学。
5. Memory 是完整事件日志；Context 是每轮从日志中投影出来、真正发给模型的 token 视图。上下文工程就是设计这个投影。
6. 截断（同内容变短，适合长日志/网页）、压缩（改写成更短表示，适合旧步骤/计划）、淘汰（整条丢弃，适合过期图片/重复观察）。另外还有外部化（大对象放变量/文件/向量库）。
7. 因为 assistant 的 tool_call 和随后的 tool_response 是一对；硬切可能拆散它们，导致模型 API 报错或模型无法理解。应按 step 边界裁剪。
8. `max_steps` 控制循环次数；token 预算控制每次输入/输出的规模。步数少不代表 token 少（单步可能塞入巨大网页），反之亦然；两者共同决定成本、延迟和超窗风险。
9. `AgentGenerationError` 通常来自模型/网络/鉴权/超窗，重试整个 Agent 循环没有意义，应直接抛出并在应用层处理；`AgentParsingError` 来自模型输出格式问题，可以写回 error observation，让模型下一轮修正。
10. 保留 `tool_calls + observations + error`，丢掉 system prompt、assistant 原始输出和 planning 文本。它用于“更新计划”时给规划器一个更干净、更短的视图。
11. 把大 DataFrame/文件/对象留在 Python executor 的变量里，只 `print` 摘要（shape、head、统计量）；上下文只看到摘要和变量名。这样输入 token 大幅减少，但要注意 executor state 的隔离和清理。
12. 任务：Pin；错误：未解决前全量保留，解决后摘要；旧成功步骤：结构化摘要；大工具输出：外部化 + 摘要 + 指针；图片：只留最近 1~2 张；敏感信息：永不进入上下文。

</details>

### 8.2 小练习

1. **观察上下文增长**：用 6.3 的 `log_context` 跑一个 5 步任务，记录每步的 `messages` 数量和字符数，画出增长曲线。把 `max_steps` 改成 10，观察总 token 是否近似二次增长。
2. **实现保留策略**：用 3.7 的 `compact_old_steps`，比较“全量保留”和“最近 4 步 + 旧步骤 300 字摘要”两种策略的任务成功率、平均步数和 token 成本。
3. **制造并修复错误**：让工具对非法城市抛异常，观察 `ActionStep.error` 和下一轮 prompt；然后修改工具的 docstring，限定允许的城市枚举，看错误率是否下降。
4. **对比 summary_mode**：设置 `planning_interval=2`，分别在 `write_memory_to_messages(summary_mode=False/True)` 下打印消息，比较规划器看到的内容差异。

---

## 9. 关键术语中英对照

| 英文 | 中文 | 一句话解释 |
|---|---|---|
| Agent | 智能体 | 用 LLM 推理、规划并调用工具与环境交互的系统 |
| ReAct | 推理 + 行动 | Thought → Action → Observation 的循环模式 |
| Thought | 思考 | 模型的内部推理/计划，通常写在 assistant 消息里 |
| Action | 行动 | 一次工具调用或一段可执行代码 |
| Observation | 观察 | 环境/工具返回的结果，必须由框架注入 |
| Chain-of-Thought (CoT) | 思维链 | 让模型逐步推理的提示技巧，不调用外部工具 |
| Function Calling / Tool Calling | 函数调用 / 工具调用 | 模型输出结构化的工具名和参数 |
| Code Agent | 代码智能体 | 用可执行代码表示 Action 的 Agent |
| ToolCallingAgent | 工具调用智能体 | 用 JSON tool_calls 表示 Action 的 Agent |
| MultiStepAgent | 多步智能体 | smolagents 的核心抽象，一次执行一个 thought + tool call |
| System Prompt | 系统提示 | 定义角色、工具、输出格式和循环规则的持久指令 |
| Chat Template | 聊天模板 | 把消息列表渲染成模型特定 prompt 的规则 |
| Context Window | 上下文窗口 | 模型一次能读取的最大 token 数 |
| Context Engineering | 上下文工程 | 决定每轮把哪些信息以什么形式放进窗口 |
| Working Memory | 工作记忆 | 当前上下文中的任务状态和近期轨迹 |
| Episodic Memory | 情景记忆 | 完整的历史轨迹/事件日志 |
| Long-term Memory | 长期记忆 | 外部知识库、向量库、文件等 |
| Memory Step | 记忆步 | `SystemPromptStep` / `TaskStep` / `ActionStep` / `PlanningStep` |
| ActionStep | 行动步 | 一次 ReAct 步骤的完整事务日志 |
| TaskStep | 任务步 | 用户任务及其输入 |
| SystemPromptStep | 系统提示步 | 保存 system prompt |
| PlanningStep | 计划步 | 规划器生成的计划及其输入 |
| FinalAnswerStep | 最终答案步 | 循环终止时的输出 |
| Stop Sequence | 停止序列 | 让模型在指定标记前停止生成的字符串 |
| Stop and Parse | 停止并解析 | 模型停住 → 框架解析 Action → 执行 → 注入 Observation |
| Truncation | 截断 | 保留内容的一部分，丢弃其余字符 |
| Summarization / Compression | 摘要 / 压缩 | 把内容改写成更短的表示 |
| Eviction | 淘汰 | 整条丢弃不再需要的内容 |
| Externalization | 外部化 | 大对象放外部存储，上下文只留指针/摘要 |
| Token Budget | Token 预算 | 为输入、输出、历史分配的最大 token 数 |
| Max Steps | 最大步数 | 循环的硬步数上限 |
| Hallucination | 幻觉 | 模型编造事实或工具结果 |
| Grounding | 接地 | 让模型输出基于真实工具/检索结果 |
| Trajectory | 轨迹 | 一次任务中所有步骤的完整记录 |
| Step Callback | 步回调 | 每步结束时执行的钩子，可用于裁剪/监控 |
| Replay | 回放 | 重新展示 Agent 的完整步骤，用于调试 |
| Agentic RAG | 智能体式 RAG | Agent 自主决定检索、验证、整合信息 |
| Orchestrator | 编排器 | 多 Agent 系统中负责任务分发的角色 |
| Guardrail | 护栏 | 对输入/输出/工具调用进行约束和校验 |
| Idempotency | 幂等 | 同一操作重复执行不会产生额外副作用 |
| Circuit Breaker | 熔断器 | 失败达到阈值后快速停止，避免雪崩 |

---

## 10. 对应仓库单元路径

| 主题 | 仓库路径 | 本课对应章节 |
|---|---|---|
| Agent 定义、Agency 光谱 | [units/en/unit1/what-are-agents.mdx](../units/en/unit1/what-are-agents.mdx) | 1.1 |
| Thought-Action-Observation 循环 | [units/en/unit1/agent-steps-and-structure.mdx](../units/en/unit1/agent-steps-and-structure.mdx) | 1.2、2.1 |
| Thought、CoT、ReAct | [units/en/unit1/thoughts.mdx](../units/en/unit1/thoughts.mdx) | 2.5 |
| Action 类型、stop and parse | [units/en/unit1/actions.mdx](../units/en/unit1/actions.mdx) | 2.4 |
| Observation 追加与反馈 | [units/en/unit1/observations.mdx](../units/en/unit1/observations.mdx) | 2.1、2.2 |
| Messages、chat template | [units/en/unit1/messages-and-special-tokens.mdx](../units/en/unit1/messages-and-special-tokens.mdx) | 2.6 |
| 从零 Agent、stop sequence 翻车示例 | [units/en/unit1/dummy-agent-library.mdx](../units/en/unit1/dummy-agent-library.mdx) | 2.3、2.4 |
| 第一个 smolagents Agent、prompt 模板 | [units/en/unit1/tutorial.mdx](../units/en/unit1/tutorial.mdx) | 6.2 |
| Unit 2.1 总览 | [units/en/unit2/smolagents/introduction.mdx](../units/en/unit2/smolagents/introduction.mdx) | 5.1 |
| smolagents 定位、MultiStepAgent | [units/en/unit2/smolagents/why_use_smolagents.mdx](../units/en/unit2/smolagents/why_use_smolagents.mdx) | 5.1 |
| CodeAgent 与循环步骤 | [units/en/unit2/smolagents/code_agents.mdx](../units/en/unit2/smolagents/code_agents.mdx) | 5.2~5.6 |
| ToolCallingAgent | [units/en/unit2/smolagents/tool_calling_agents.mdx](../units/en/unit2/smolagents/tool_calling_agents.mdx) | 5.7 |
| 工具定义与调用 | [units/en/unit2/smolagents/tools.mdx](../units/en/unit2/smolagents/tools.mdx) | 6.2 |
| 截图淘汰、step_callback | [units/en/unit2/smolagents/vision_agents.mdx](../units/en/unit2/smolagents/vision_agents.mdx) | 3.6、3.7 |
| 计划、max_steps、多 Agent | [units/en/unit2/smolagents/multi_agent_systems.mdx](../units/en/unit2/smolagents/multi_agent_systems.mdx) | 4.2、5.2 |
| 记忆、RAG、检索 Agent | [units/en/unit2/smolagents/retrieval_agents.mdx](../units/en/unit2/smolagents/retrieval_agents.mdx) | 3.3、3.7 |

> 说明：`units/en` 是课程英文源稿；本笔记只引用英文源稿，不涉及其他语种译文。`MultiStepAgent` 的方法细节来自 `smolagents 1.26.0` 源码，属于对课程内容的补充，不是课程原文。

---

## 11. 下一步

- **下一课（第四课）建议**：规划、记忆与多 Agent 协作——把本课的“单循环”扩展成“计划 → 执行 → 反思 → 委派”的层次结构。
- **配套阅读**：先读 `unit2/smolagents/code_agents.mdx`，再读 `multi_agent_systems.mdx`，最后用 `retrieval_agents.mdx` 把长期记忆接上。
- **练习目标**：能独立解释“为什么多步 Agent 的 token 成本是 O(n²)”“为什么 Observation 必须由框架注入”“max_steps 到了应该返回什么”，并能用 `step_callback` 写出一个最小的上下文保留策略。

---

### 附：5 条速记

1. **ReAct = 无状态循环 + 工具反馈。**
2. **Memory 是日志，Context 是视图；上下文工程就是投影策略。**
3. **Thought/Action 归模型，Observation 归环境；stop sequence 是边界。**
4. **Pin 任务、摘要旧步、淘汰过期、外部化大对象。**
5. **final_answer 终止、max_steps 兜底、error observation 促自愈。**
