# 第二课：工具调用与 Function Calling

> **课程**：agents-course 精读 · 第二课
> **前置**：第一课（Agent = LLM + 工具 + 循环；Thought–Action–Observation / ReAct）
> **本课目标**：讲清"模型不会执行任何东西"这件事的全部工程后果——谁解析、谁执行、结果怎么回去、schema 怎么设计、多工具怎么选、失败了怎么办。
> **源稿依据**：`units/en/unit1/tools.mdx`、`units/en/unit1/actions.mdx`、`units/en/unit1/observations.mdx`、`units/en/unit1/agent-steps-and-structure.mdx`，并参考 `units/en/bonus-unit1/what-is-function-calling.mdx`、`units/en/unit2/smolagents/{tools,tool_calling_agents,code_agents}.mdx`（均为 Unit 2 前置内容）。

---

## 0. 结论先行（TL;DR）

1. **工具不是模型的能力，是运行时的能力。** LLM 只能"读写文本"，它输出的是**调用意图的文本表示**；真正解析、执行、把结果塞回上下文的是你写的 Agent runtime。所谓"模型调用了工具"，全程是 runtime 在替它跑腿。
2. **一次工具调用是一个闭环，不是一个函数。** 模型出意图 → runtime 解析（stop & parse）→ runtime 执行 → 结果作为 Observation **追加进消息列表** → 整段上下文**重新喂给模型**。少任何一环，模型就看不到结果。
3. **模型是无状态的。** 它不记得上一次调用，每次都是把完整对话（含历史工具结果）重新读一遍。所以"上下文工程"比"提示词技巧"重要：你往上下文里放什么，决定它下一步想什么。
4. **schema 不是文档，是接口契约（IDL）。** 工具名 + 描述 + 参数类型 + 返回值类型 = 一份要交给"编译器"（模型）看的接口定义；写得含糊，等于给 Java 接口起了个 `doStuff(Object o)` 的名字。
5. **工具的设计目标不是"能跑"，而是"被选对、被填对、被读懂"。** 描述要回答"什么时候该用我、什么时候别用我"，参数要收敛取值空间，返回值要对模型可读且足够小。
6. **失败是常态，不是异常。** 超时、参数幻觉、工具名幻觉、空结果、死循环都属于正常输入流；正确做法是把错误**结构化后当 Observation 回灌**，让模型自己纠偏，并辅以步数/时间/token 预算兜底。
7. **工具数量与选择准确率成反比。** 十几个描述重叠的工具，效果通常不如 5 个边界清晰的工具 + 一层路由（按场景分组 / 子 Agent）。

一句话版本：**Function calling = 用文本协议做 RPC，模型只负责生成调用点，runtime 负责序列化、鉴权、超时、重试和把结果写回上下文。**

---

## 1. 为什么需要工具

### 1.1 LLM 的三个硬约束

| 约束 | 表现 | 后果 |
|---|---|---|
| **只能文本进、文本出** | 没有 socket、没有文件句柄、没有时钟 | 想让世界发生变化，必须由外部代码代劳 |
| **知识有截止日期** | 训练数据只覆盖到某个时间点 | 问"今天天气"会一本正经地编（源稿的经典例子：不给搜索工具就直接问天气 = 幻觉） |
| **擅长模式匹配，不擅长精确计算与状态** | 大数乘法、汇率换算、计数 | 给个计算器工具，比指望模型"算对"可靠得多 |

源稿对"好工具"的定义只有一句，但很关键：**好工具是能补足 LLM 短板的东西**（`units/en/unit1/tools.mdx` 原文：*A good tool should be something that complements the power of an LLM*）。所以要按"模型弱在哪"来选工具，而不是按"我们后端有哪些接口"来堆工具。

常见工具类型（源稿表格的扩展）：

| 类型 | 例子 | 补的是哪个短板 |
|---|---|---|
| 检索 / 搜索 | Web search、向量库检索、内部文档 | 知识截止、私有数据 |
| 计算 / 执行 | 计算器、Python 解释器、SQL 查询 | 精确计算、数据处理 |
| 外部系统 API | GitHub、Jira、支付、CRM | 副作用、真实世界状态 |
| 交互 | 发邮件、发消息、提交工单 | 与人和系统通信 |
| 感知 | 读网页、读图片、读传感器 | 输入模态 |

### 1.2 一个工具由什么组成

源稿给的最小四元组（`units/en/unit1/tools.mdx`）：

- **Textual description**：这个函数做什么（会注入 system prompt）
- **Callable**：真正干活的函数
- **Arguments with typings**：入参名 + 类型
- **Outputs with typings**（可选）：返回类型

注意这个四元组里**没有"实现"**。对模型来说，工具的"实现"是黑盒，它只有这份**接口描述**。这一点是后面所有 schema 设计原则的源头。

### 1.3 Java 视角映射（给 8 年 Java 经验的你）

这套东西对后端工程师其实非常眼熟，只是换了名字：

| Java 世界 | Agent 世界 | 说明 |
|---|---|---|
| `interface` + Javadoc | tool schema | 模型只看得到签名和注释，看不到实现 |
| 编译期类型检查 | **没有**，只有运行时校验 | 模型输出的 JSON 完全可能类型错、字段缺、名字编造 |
| Spring 容器 + 反射派发 | Agent runtime 的 tool dispatcher | 按 `name` 找 bean，按 `arguments` 注入 |
| gRPC / Protobuf IDL | JSON Schema / MCP | 用契约描述"能调什么、要传什么" |
| 幂等键、超时、重试、熔断 | 工具的失败处理策略 | 分布式调用的老问题，一个都没少 |
| 链路追踪 trace / 请求日志 | Agent memory（action log） | 每一步都记录，且会被**重新放进下一次请求** |
| 无状态服务（stateless） | 模型每次全量重放上下文 | 模型侧不保存任何会话状态 |
| JDBC 统一数据库访问 | MCP 统一工具接入 | 换供应商不用重写适配层 |

> 一句话对照：**写工具 ≈ 写一个对外 RPC 接口，但调用方是一个会瞎猜参数、会编造方法名、看不懂 JSON 嵌套 5 层的客户端。** 接口设计得越"防呆"，效果越好。

---

## 2. Function calling 的完整闭环

### 2.1 一次调用发生了什么（时序）

```
用户: "巴黎现在天气怎么样？"
   │
   ├─① runtime 组装 prompt：system(角色 + 工具清单 + 输出格式) + 历史消息 + 本轮问题
   │
   ├─② LLM 生成文本（只生成文本！）
   │     Thought: 需要实时数据，调用 get_weather
   │     Action: {"action":"get_weather","action_input":{"city":"Paris"}}
   │     ← 到这里模型必须"停"，不能继续编结果
   │
   ├─③ runtime 解析：stop & parse → 得到 tool_name + arguments（可能失败 → 也要回灌）
   │
   ├─④ runtime 执行：查表、鉴权、超时、真正调用 API
   │
   ├─⑤ runtime 把结果作为 Observation 追加到消息列表（role = tool / 或作为 user 侧文本）
   │
   └─⑥ 带着新增的 Observation 重新请求 LLM → 模型基于"看到了结果"再生成
         Thought: 已经拿到数据
         Final Answer: 巴黎 18°C，多云
```

关键认知（源稿 `units/en/unit1/tools.mdx` 明确写了）：**工具调用的步骤通常对用户不可见**，runtime 把它作为新消息追加到对话里再送进模型；用户视角像是"模型直接用了工具"，实际是整个执行过程由 Agent 在后台完成。

再叠加一层：如果 Observation 是错误或信息不全，模型会**重新进入循环**（改参数、换工具、或者告诉用户做不到）。这就是 ReAct 循环——本质是一个 **while 循环，直到目标达成或预算耗尽**（`units/en/unit1/agent-steps-and-structure.mdx` 用的就是 `while` 类比）。

### 2.2 最小可运行示例：手写一个 40 行 runtime

不依赖任何框架，把闭环的四个环节显式写出来（可直接 `python` 运行，内置一个"假模型"以便离线观察循环）：

```python
import json


# ---- 工具 1：一个有明确 schema 和明确失败语义的工具 ----
def get_weather(city: str) -> str:
    db = {"Paris": "18°C, cloudy", "New York": "15°C, partly cloudy"}
    if city not in db:
        raise ValueError(f"unknown city: {city}")
    return db[city]


TOOLS = {"get_weather": get_weather}

# ---- 工具描述：会被注入 system prompt，模型只看到这一段 ----
TOOL_SPEC = (
    "Tool Name: get_weather, Description: Get current weather for a city., "
    "Arguments: city: str, Outputs: str"
)

SYSTEM = f"""You are a weather assistant.
Available tools:
{TOOL_SPEC}

Answer using exactly one of these two formats:
Thought: <reasoning>
Action:
{{"action": "tool_name", "action_input": {{...}}}}

or
Thought: <reasoning>
Final Answer: <answer>
"""


def fake_llm(messages):
    """离线替身：模拟模型按剧本输出，方便看清循环。真实场景换成 API 调用。"""
    last = messages[-1]
    if last["role"] == "user":
        city = last["content"].split()[-1].strip("?？")
        return (
            "Thought: 需要实时数据，调用 get_weather。\n"
            'Action:\n{"action": "get_weather", "action_input": {"city": "%s"}}' % city
        )
    return "Thought: 已拿到观测。\nFinal Answer: %s" % last["content"]


def run(question, max_steps=5):
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": question},
    ]
    for _ in range(max_steps):                      # 预算兜底：防死循环
        raw = fake_llm(messages)                    # ② 模型只产出文本
        messages.append({"role": "assistant", "content": raw})

        if "Action:" not in raw:                    # 没有 Action → 收尾
            return raw.split("Final Answer:")[-1].strip()

        call = json.loads(raw.split("Action:", 1)[1].strip())   # ③ stop & parse
        try:
            result = TOOLS[call["action"]](**call["action_input"])   # ④ 执行
        except Exception as e:
            result = "ERROR: %s: %s" % (type(e).__name__, e)          # 失败也回灌
        messages.append({"role": "tool", "content": result})          # ⑤ 回灌

    return "达到 max_steps，放弃"


print(run("What is the weather in Paris?"))   # 18°C, cloudy
print(run("What is the weather in Mars?"))    # ERROR: ValueError: unknown city: Mars
```

这 40 行里藏着后面所有工程问题的种子：

- 第 ③ 步**可能抛 `JSONDecodeError`**（模型输出格式跑偏）→ 需要解析容错；
- `call["action"]` 可能是**不存在的工具名**（工具名幻觉）→ 需要白名单校验；
- `call["action_input"]` 可能**缺字段/类型错**（参数幻觉）→ 需要在边界做校验；
- 第 ⑤ 步一旦把 `"ERROR: ..."` 也当成普通文本，模型就**必须能从文本里读出"这是失败"** → 错误信息要可判别、可行动；
- `max_steps` 是**必须项**，不是优化项。

### 2.3 原生 function calling 与"提示词 ReAct"的差别

上面那套是**用提示词约定格式**（Unit 1 的做法）。现代模型（GPT-4 起）还有另一条路：**模型被微调过，原生就会按协议输出结构化调用**（`units/en/bonus-unit1/what-is-function-calling.mdx`）。

两者对比：

| 维度 | 提示词约定（Prompted ReAct） | 原生 Function Calling |
|---|---|---|
| 能力来源 | 靠模型泛化 + system prompt 里的格式说明 | 靠**微调**学到的能力，少依赖提示词 |
| 协议载体 | system prompt 里的约定文本 | API 的 `tools` 参数 + 特殊 token（如 `[AVAILABLE_TOOLS]`、`[TOOL_CALLS]`、`[TOOL_RESULTS]`） |
| 消息形态 | 纯 assistant 文本，runtime 正则/JSON 解析 | 新增 role：`assistant.function_call` + `role: "tool"` 的结果消息 |
| 稳定性 | 格式跑偏要自己兜 | 解析由 provider 保证，参数是结构化 JSON |
| 代价 | 无需模型支持，什么模型都能用 | 受模型/provider 支持面限制；部分 provider 的参数类型支持不完整 |

原生 function calling 的消息形态（源稿 Mistral 例子，注意 `role: "tool"` 这一条就是"结果回灌"）：

```python
conversation = [
    {"role": "user", "content": "What's the status of my transaction T1001?"},
    {"role": "assistant", "content": "",
     "function_call": {"name": "retrieve_payment_status",
                       "arguments": "{\"transaction_id\": \"T1001\"}"}},
    {"role": "tool", "name": "retrieve_payment_status",
     "content": "{\"status\": \"Paid\"}"},
    {"role": "assistant", "content": "Your transaction T1001 has been successfully paid."},
]
```

注意三点，面试常问：

1. `arguments` 是**字符串形式的 JSON**，不是对象——所以"参数是 JSON 文本、需要 runtime 反序列化并校验"这件事没变。
2. `role: "tool"` 消息是**你构造的**，不是模型生成的。模型只生成了第 2 条。
3. 这些 role 在底层会由 **chat template 渲染成特殊 token**（`units/en/unit1/messages-and-special-tokens.mdx`）——模型看到的是 token 序列，不是"消息对象"。

### 2.4 为什么必须 stop and parse

源稿 `units/en/unit1/actions.mdx` 把这条单独立了一节，因为它是最容易被忽略、又最容易炸的地方：

- 模型一旦在 Action 后面**继续生成**，它会顺手把"工具结果"也编出来（幻觉闭环），你的 parser 拿到的是"意图 + 编造的结果"混在一起；
- 生成的 token 必须是**可解析的完整单元**（完整 JSON / 完整代码块），否则 parser 只能报错重来，浪费一轮 token；
- 所以要在协议里定义**明确的终止信号**：JSON Agent 靠"一个完整 JSON 对象结束"，Code Agent 靠"代码块结束 + `print(final_answer)`"，原生 function calling 靠 provider 的 `finish_reason = tool_calls`。

Java 类比：这就是**序列化边界**。你不能在 protobuf 消息后面接着写日志文本还指望对面能解析。

### 2.5 三种"动作表示法"，别混为一谈

源稿 `actions.mdx` 与 `tool_calling_agents.mdx` 区分了三类 Agent：

| 类型 | Action 长什么样 | 谁执行 | 优点 | 风险 |
|---|---|---|---|---|
| **JSON Agent** | 一个 JSON 对象 `{"action": ..., "action_input": {...}}` | runtime 解析后调函数 | 易解析、易审计、权限好控 | 表达力弱：循环、条件、变量处理要多次往返 |
| **Code Agent** | 一段可执行代码（通常 Python） | 外部解释器/沙箱 | 表达力强、可组合、可复用变量、步数更少 | **执行 LLM 生成的代码 = 高危**，必须沙箱 |
| **Function-calling Agent** | JSON Agent 的子类，但由**微调模型**产生，每个 action 一条新消息 | runtime / provider | 格式最稳 | 依赖模型支持；工具多时选择仍会错 |

`smolagents` 的默认选择是 **Code Agent**（论文 *Executable Code Actions Elicit Better LLM Agents*），理由：可组合、能直接操作复杂对象、能表达任意计算、且高质量代码本来就在训练数据里。但**代码执行安全**必须自己兜（源稿明确提示 prompt injection 与恶意代码风险，建议用框架自带沙箱）。

选型建议：
- 工具多、权限敏感、要给非技术同事看 trace → JSON / Function calling
- 需要"取数据 → 过滤 → 聚合 → 再判断"这类多步数据处理 → Code Agent（+沙箱）
- 老模型 / 自托管小模型无原生支持 → 提示词 ReAct（JSON 格式）

---

## 3. 工具描述与参数 schema 的设计要点

### 3.1 schema 的五个字段，一个都不能省

无论手写还是用 `@tool` 自动生成（`units/en/unit1/tools.mdx` 的 `Tool` 类 / `units/en/unit2/smolagents/tools.mdx` 的 `@tool` 与 `Tool` 子类），本质都是这五件事：

| 字段 | 作用 | 写坏了会怎样 |
|---|---|---|
| `name` | 路由键 | 名字含糊/重名 → 选错工具 |
| `description` | 语义匹配的主要依据 | 只写"做什么"不写"何时用" → 该用时不用、不该用时乱用 |
| `inputs`（名 + 类型 + 描述） | 参数填充 | 类型松、描述空 → 参数幻觉、类型错 |
| `output_type` | 模型对返回值的预期 | 声明 `str` 却返回嵌套 JSON → 模型读不懂 |
| （隐含）**错误语义** | 失败时返回什么 | 静默返回空 → 模型以为成功，继续瞎编 |

`smolagents` 里 `@tool` 是靠 **函数名 + docstring + 类型注解**自动推导出这份描述的（Unit 1 的 `@tool` 装饰器用 `inspect` 做同样的事）。因此**写好 Python 签名和 docstring 就是写好 schema**——这也是为什么源稿反复强调"函数名要清晰、docstring 要带 `Args:` 且逐个参数解释"。

```python
from smolagents import tool

@tool
def catering_service_tool(query: str) -> str:
    """
    This tool returns the highest-rated catering service in Gotham City.

    Args:
        query: A search term for finding catering services.
    """
    ...
```

### 3.2 description 的四段式模板

模型是靠**描述文本**做语义路由的。只写"做什么"通常不够，建议四段（越靠前越重要）：

1. **做什么**：一句话，动词开头。
2. **什么时候用**：触发条件，尽量带上用户会说的关键词。
3. **什么时候不要用**：与相邻工具的边界（这条最能降低误选）。
4. **返回什么 + 限制**：返回结构、单位、是否分页、有无副作用、频率限制。

示例对照：

```text
# ❌ 只写了"做什么"，模型无法判断边界
Tool Name: search, Description: Search., Arguments: q: str, Outputs: str

# ✅ 有触发条件、边界、返回约定
Tool Name: search_internal_docs,
Description: 在公司内部知识库中检索制度、流程类文档。当用户询问公司政策、
  报销流程、IT 支持流程时使用。不要用于查询实时业务数据（如订单状态），
  那应使用 query_order。返回最多 5 条片段，每条含 title 与 snippet。
Arguments: query: str (自然语言问题，中文或英文均可)
Outputs: list[{title: str, snippet: str, url: str}]
```

### 3.3 参数设计的 7 条硬规则

1. **参数个数 ≤ 5**，超过就说明这个工具在做多件事，拆开。
2. **类型要"窄"**：能用 `enum` 就别用自由 `str`（`unit: "celsius" | "fahrenheit"`）；能用 `int` 就别用 `str` 再自己解析。
3. **命名即文档**：`city` 优于 `location` 优于 `input`；不要出现 `data`、`params`、`options` 这种万能字段（模型不知道往里塞什么）。
4. **结构化数据不要塞进字符串**：不要 `filters: "status=paid&type=A"`，要 `filters: {status: str, type: str}`。
5. **必填/可选要显式**，可选参数要给默认值，并说明"不传时的行为"。
6. **单位、格式、时区写在参数描述里**（`date: "YYYY-MM-DD"`），模型不会猜。
7. **避免布尔反义**：`include_archived: bool` 好过 `exclude_archived: bool`，双否定最容易填反。

### 3.4 返回值设计：给模型看，不是给日志看

- **小**：只返回决策需要的字段。一个返回 200 行原始 JSON 的工具会瞬间吃掉上下文预算，并稀释真正重要的信息。
- **自带语义**：`{"temp_c": 18, "condition": "cloudy"}` 优于 `{"w": 291.15, "c": 802}`（枚举码模型不认识）。
- **明确成败**：成功和失败走**同一条通道**，但要有可判别标记（见 4.4）。
- **可继续**：分页/截断要告诉模型"还有更多"，否则它会以为拿到了全集。

### 3.5 工具粒度的取舍

| 太细 | 太粗 | 合适 |
|---|---|---|
| `get_user_id`、`get_user_name`、`get_user_email` 三个工具 | `manage_user(action, payload)` 一个工具 | `get_user_profile(user_id) -> {id, name, email}` |
| 每步一次往返，步数爆炸 | 参数空间巨大，模型乱填 | 一次调用解决一个**语义完整的子任务** |

判断标准：**这个工具能不能用一句人话向同事解释清楚"什么时候用它"？** 说不清就是粒度不对。

> 关于 MCP：它解决的是"工具定义标准化 + 可复用"（任何实现 MCP 的框架都能用同一批工具，不用为每个框架重写接口），本质是工具界的 JDBC。它**不**解决"工具描述写得好不好"——协议统一 ≠ 语义清晰。

---

## 4. 多工具选择与失败处理

### 4.1 工具越多，选得越不准

这是经验规律，不是玄学：

- 候选集变大 → 描述之间的**语义重叠**被放大（都是"search"、都是"query"）；
- 参数空间变大 → 更容易出现"用了 A 工具但填了 B 工具的参数"（跨工具参数污染）；
- 上下文被工具清单占满 → 真正的问题和工具描述抢注意力。

工程手段（按性价比排序）：

1. **减少工具数量**：把 3 个只有细微差别的工具合成 1 个，用枚举参数区分。
2. **描述里写排他边界**："查询订单状态请用 `query_order`，不要用本工具"。
3. **分组 / 路由**：先让一个小模型或规则判断"这属于订单域还是文档域"，再只注入该域的工具（动态工具集）。
4. **子 Agent**：主 Agent 只暴露 `ask_order_agent(question)` 这类"能力级"工具，细节下沉。
5. **命名加前缀**：`order_query`、`doc_search`、`crm_lookup`，让名字本身携带领域信息。

### 4.2 失败分类与处理策略

把失败分三层，处理方式完全不同：

| 层 | 典型失败 | 谁该处理 | 策略 |
|---|---|---|---|
| **模型层** | 输出不是合法 JSON、工具名不存在、缺必填参数、类型错 | runtime 校验 + 回灌 | 把校验错误**原文回灌**，让它重生成（附"合法工具名列表"） |
| **工具层** | 4xx 参数非法、404 未找到、超时、5xx、限流、空结果 | runtime + 工具自身 | 可重试的退避重试；不可重试的**结构化错误**回灌；空结果要明说"查到 0 条" |
| **任务层** | 反复调用同一工具、在错误方向上打转、步数耗尽 | runtime 预算 + 提示 | `max_steps`、重复动作检测、超时、强制收敛到"我只能做到这一步" |

处理原则（和写微服务一样）：

- **可重试**：超时、429、5xx → 指数退避 + 上限，**但不要对写操作盲目重试**（必须幂等键）。
- **不可重试**：参数非法、权限不足、资源不存在 → 直接回灌错误码 + 修复建议。
- **部分成功**：批量操作返回 `succeeded: [...], failed: [...]`，别整体报错也别整体成功。
- **降级**：主工具挂了给 fallback（缓存结果 / 备用数据源 / 明确告诉用户"暂时查不到"）。

### 4.3 错误回灌的正确姿势

错误信息是**给模型看的输入**，不是给人看的日志。要满足三条：

1. **可判别**：有稳定前缀或错误码，模型能一眼看出这是失败（`ERROR[INVALID_ARG]: ...`）。
2. **可行动**：告诉它**怎么改**，而不是只告诉它错了（`city 必须是以下之一: Paris, New York`）。
3. **不泄漏**：不要把堆栈、SQL、内部 URL、密钥回灌进上下文——既污染注意力，也是信息泄漏面（prompt injection 的入口）。

```python
# ❌ 三种坏回灌
return ""                      # 模型以为成功
raise RuntimeError("boom")     # 直接炸掉整个 agent（除非你就是要中断）
return str(e)                  # 只有 "KeyError: 'city'"，模型不知道下一步

# ✅ 好回灌
return {
    "ok": False,
    "error_code": "INVALID_ARG",
    "message": "缺少必填参数 city；可用值：Paris, New York",
    "retryable": True,
}
```

同时在**工具入口做参数校验**（系统边界才校验，内部别乱加防御——模型输出就是不可信输入，这是唯一必须校验的地方）。

### 4.4 循环与预算：必须有的三个刹车

- **max_steps**：硬上限（例如 8~10 步）。
- **重复检测**：连续两次相同 `(tool, arguments)` → 注入一条提示"上次已用相同参数调用并得到该结果，请换策略或直接回答"。
- **时间 / token 预算**：单次任务总时长、上下文长度上限；超限就收敛。

这三个不是"锦上添花"，缺了在生产上一定会遇到"agent 无限重试烧钱"的事故。

---

## 5. 常见误区（症状 → 原因 → 修法）

| # | 误区 | 症状 | 修法 |
|---|---|---|---|
| 1 | **以为模型会自己执行工具** | 以为传了 tool 就会跑 | 记住：模型只产文本，执行在 runtime |
| 2 | **描述写给人看，不是给模型看** | 工具"该用不用/不该用乱用" | 四段式描述：做什么/何时用/何时别用/返回什么 |
| 3 | **返回原始大 JSON** | 上下文爆掉、后续推理变差 | 裁剪到决策必需字段，长内容给摘要 + 引用 |
| 4 | **吞异常返回空字符串** | 模型拿着空结果继续编，答案看似合理但错 | 结构化错误 + `ok: false` + 修复建议 |
| 5 | **以为模型记得上次调用** | 奇怪地"忘掉"已经查到的数据 | 无状态；结果必须显式进 messages |
| 6 | **工具堆太多、描述重叠** | 频繁选错工具、参数错位 | 合并/分组/路由/子 Agent |
| 7 | **一个工具干十件事** | 参数多且互相耦合，模型乱填 | 按"语义完整的子任务"拆 |
| 8 | **用工具补模型本职** | 例如给个工具做"改写句子" | 工具应补短板（实时数据/精确计算/副作用），不是替代推理 |
| 9 | **把 Thought 直接展示给用户** | 用户体验差、暴露内部策略 | Thought 是内部推理，对外只给 Final Answer（日志里保留） |
| 10 | **无沙箱跑 Code Agent 生成的代码** | 任意代码执行、数据外泄 | 沙箱 + 网络/文件白名单（源稿专门警告过） |
| 11 | **只测 happy path** | 上线后 500/超时/空结果就崩 | 错误注入测试：非法参数、工具名幻觉、超时、空结果 |
| 12 | **没有预算刹车** | 偶发无限循环、成本失控 | max_steps + 重复检测 + 超时 |

---

## 6. 面试口径（可直接背）

**30 秒版本**：
> Function calling 的本质是"用文本协议做 RPC"。模型没有执行能力，它只根据 system prompt 里的工具 schema 生成一次结构化的调用意图（JSON 或代码），然后**停止生成**；runtime 负责 stop & parse、参数校验、真正执行工具，并把结果作为 Observation 追加回消息列表，再整段重放给模型，模型据此决定继续调工具还是给最终答案。所以工程重点在三处：schema 设计（决定选得对不对、填得对不对）、错误回灌（失败要可判别可行动）、预算控制（防死循环）。

**高频追问**：

- *JSON Agent 和 Code Agent 怎么选？* → Code 表达力强、步数少，但需要沙箱；JSON 易审计易控权，适合工具多、权限敏感的场景。
- *模型输出格式错了怎么办？* → 解析失败不抛给用户，回灌"格式错误 + 正确格式示例"，并设重试上限。
- *工具很多怎么保证选对？* → 减数量、写排他边界、动态工具集/路由、子 Agent。
- *原生 function calling 和 ReAct 提示词的区别？* → 前者是微调得到的能力（协议级、更稳），后者是提示词策略（模型无关、需自己兜格式）。
- *怎么防幻觉调用？* → 工具名白名单校验、参数 schema 校验、不存在的资源返回明确 404 语义、禁止把"编造的结果"当 Observation。

---

## 7. 自测题（先答，再展开）

**Q1.** 模型说"我已调用天气工具，巴黎 18°C"。这句话哪里有问题？
<details><summary>答案</summary>
模型不能调用工具，也不能拿到结果。18°C 若没经过 runtime 执行，就是幻觉。任何"结果"必须来自 Observation。
</details>

**Q2.** 为什么工具调用的结果需要被"追加到消息列表"而不是"存在某个变量里"？
<details><summary>答案</summary>
模型无状态，每次请求都是把完整上下文重放一遍。只有进入 messages（上下文）的信息才会被模型"看到"。
</details>

**Q3.** 你的 `search` 工具和 `query_order` 工具经常被混用，最可能的原因和最省事的修法？
<details><summary>答案</summary>
描述里没有排他边界（都只说"search/query"）。修法：在各自描述里写明"什么时候不要用我，应该用哪个"，必要时加命名前缀。
</details>

**Q4.** 工具返回 200 行 JSON，会带来什么后果？怎么改？
<details><summary>答案</summary>
挤占上下文预算、稀释关键信息、增加模型抓错字段的概率。改法：只返回决策必需字段 + 摘要 + 引用/分页标识。
</details>

**Q5.** 工具超时了，你的代码 `return ""`。为什么这是最坏的处理？
<details><summary>答案</summary>
模型无法区分"失败"和"成功但结果为空"，会基于空结果继续推理，产出看似合理但错误的答案。应返回结构化错误（ok/code/retryable/建议）。
</details>

**Q6.** stop and parse 中的"stop"如果没做到，会发生什么？
<details><summary>答案</summary>
模型会继续生成，可能把"工具结果"一起编出来，parser 拿到"意图 + 伪造结果"的混合文本，等于幻觉被当成事实写进上下文。
</details>

**Q7.** 同一个问题，Code Agent 用了 2 步，JSON Agent 用了 6 步。为什么？什么时候仍选 JSON？
<details><summary>答案</summary>
Code 能在一个代码块里写循环/条件/变量，把多次往返压成一步；JSON 一次只能表达一个调用。仍选 JSON 的场景：工具多需要严格控权、要审计每次调用、执行环境不允许跑生成代码。
</details>

**Q8.** 设计一个"发送邮件"工具，写出它的 schema 要点（提示：注意副作用）。
<details><summary>答案</summary>
需包含：明确描述（何时用/何时别用，强调有副作用）；参数 `to`（邮箱格式校验）、`subject`、`body`、可选 `cc`；`idempotency_key` 防重发；返回 `{ok, message_id}` 或结构化错误；权限/频率限制写在描述里；写操作建议先向用户确认再执行（human-in-the-loop）。
</details>

**练习**：把 2.2 的示例改造成"两个工具"（加一个 `get_time(city)`），并故意让模型调用一个不存在的工具 `get_weather2`，观察并修复 runtime 的报错路径（要求：错误回灌后模型能改调 `get_weather`）。

---

## 8. 关键术语中英对照

| 英文 | 中文 | 一句话解释 |
|---|---|---|
| Tool | 工具 | 给 LLM 用的函数，有描述、参数类型、可调用体 |
| Tool / Function Schema | 工具（函数）模式 | 工具名 + 描述 + 参数类型 + 返回类型的契约 |
| Function Calling | 函数调用 | 模型输出结构化调用意图、runtime 执行的整套机制 |
| Tool Call | 工具调用 | 一次具体的"调哪个工具、传什么参数"的意图 |
| Action | 动作 | Agent 对环境的一次操作（JSON / 代码 / 原生调用） |
| Observation | 观测 | 动作执行后返回给模型的反馈，被追加进上下文 |
| Thought | 思考 | 模型的内部推理，不一定对用户可见 |
| ReAct | 推理 + 行动 | Thought/Action/Observation 交替的提示词范式 |
| Chain-of-Thought (CoT) | 思维链 | 只推理不调工具的"一步步想" |
| Stop and Parse | 停止并解析 | 生成完动作即停止，由外部解析器解析 |
| System Prompt | 系统提示词 | 注入角色、工具清单、输出格式的持久指令 |
| Chat Template | 聊天模板 | 把 messages 渲染成带特殊 token 的单一 prompt |
| Special Token | 特殊 token | 标记角色/边界/工具调用的保留 token |
| JSON Agent | JSON 智能体 | 用 JSON 表达动作的 Agent |
| Code Agent | 代码智能体 | 用可执行代码表达动作的 Agent（需沙箱） |
| Tool Routing | 工具路由 | 在大量工具中决定"该给模型看哪些/用哪个" |
| Tool Hallucination | 工具幻觉 | 调用不存在的工具、或编造参数/结果 |
| Idempotency | 幂等 | 同一请求重复执行结果一致（写操作必备） |
| Grounding | 落地/有据 | 回答基于真实检索/执行结果而非模型记忆 |
| Context Window | 上下文窗口 | 模型一次能读的 token 上限 |
| MCP (Model Context Protocol) | 模型上下文协议 | 标准化"怎么把工具提供给模型"的开放协议 |
| Trace / Action Log | 执行轨迹/动作日志 | 每一步的 thought/action/observation 记录 |

---

## 9. 对应仓库单元与下一步

**本课主源稿（必读，按顺序）**

| 单元路径 | 讲了什么 | 与本课的对应 |
|---|---|---|
| `units/en/unit1/tools.mdx` | 工具定义四元组、描述注入 system prompt、`@tool` 自动生成描述、MCP | 第 1、3 节 |
| `units/en/unit1/actions.mdx` | Action 的三种表示、stop and parse、Code Agent 的利弊与安全风险 | 第 2.4、2.5 节 |
| `units/en/unit1/observations.mdx` | Observation 如何被解析/执行/追加，观测类型表 | 第 2.1、4.3 节 |
| `units/en/unit1/agent-steps-and-structure.mdx` | Alfred 天气 Agent 完整循环、while 类比 | 第 2.1 节 |
| `units/en/unit1/thoughts.mdx` | Thought 类型表、CoT vs ReAct | 第 2 节背景 |
| `units/en/unit1/messages-and-special-tokens.mdx` | messages、chat template、特殊 token | 第 2.3 节 |
| `units/en/unit1/quiz2.mdx` | 官方小测（题 1、2 就是本课内容） | 自测补充 |

**前置/延伸（Unit 2 及 Bonus）**

| 单元路径 | 用途 |
|---|---|
| `units/en/bonus-unit1/what-is-function-calling.mdx` | 原生 function calling 的消息形态与特殊 token（`[AVAILABLE_TOOLS]` / `[TOOL_CALLS]` / `[TOOL_RESULTS]`） |
| `units/en/unit2/smolagents/tools.mdx` | `@tool` vs `Tool` 子类、`inputs` schema 写法、默认工具箱、Hub/LangChain/MCP 工具复用 |
| `units/en/unit2/smolagents/tool_calling_agents.mdx` | JSON blob 与代码动作的对比 |
| `units/en/unit2/smolagents/code_agents.mdx` | `MultiStepAgent` 主循环：`write_memory_to_messages` → 生成 → 解析 → 执行 → 记入 `ActionStep` |
| `units/en/unit3/agentic-rag/tools.mdx` | 真实场景里把检索封装成工具（第三课之后） |

**下一课预告**：ReAct 循环与上下文工程——为什么"放什么进上下文"比"提示词怎么写"更决定 Agent 表现；以及 `smolagents` 的 `MultiStepAgent` 循环源码级拆解。
