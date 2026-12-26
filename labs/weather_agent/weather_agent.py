#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
天气问答 Agent —— smolagents 最小可运行示例
（对应 Hugging Face AI Agents Course · Unit 2 · smolagents）

它只有一个文件、一个真实工具、一个问答 Agent：

    get_weather(city)  →  调 Open-Meteo 公开接口（免费、无需 Key），真实查天气
    ToolCallingAgent   →  由 LLM 决定"要不要调工具、调哪个、参数填什么"

运行方式（Python ≥ 3.11 + uv）：

    # 1) 有 Key：真正让大模型来思考并调用工具
    export HF_TOKEN=hf_xxxxxxxx
    uv run --with smolagents weather_agent.py "北京现在适合跑步吗？"

    # 2) 无 Key：脚本化复现一次 ReAct 循环（工具是真的，天气数据是真的，只有"思考"是写死的）
    uv run --with smolagents weather_agent.py --demo "上海今天天气怎么样？"

可选环境变量：
    HF_TOKEN              Hugging Face 访问令牌（调用在线模型必需）
    WEATHER_AGENT_MODEL   覆盖默认模型 ID，默认 Qwen/Qwen2.5-72B-Instruct
"""

from __future__ import annotations

import json
import os
import sys

from smolagents import InferenceClientModel, ToolCallingAgent, tool

# ---------------------------------------------------------------------------
# 第一部分：真实可用的天气工具
# ---------------------------------------------------------------------------


# @tool 会把「函数名 + 类型注解 + docstring」自动变成给 LLM 看的工具说明书。
# 注意：smolagents 要求 @tool 函数是"自包含"的 —— 所有 import 都写在函数体内，
# 不引用模块级变量。否则后续把工具序列化 / push_to_hub 时会校验失败。
@tool
def get_weather(city: str) -> str:
    """查询指定城市的实时天气（天气状况、气温、体感温度、湿度、风速）。

    Args:
        city: 城市名称，中英文均可，例如 "北京"、"上海"、"Tokyo"。

    Returns:
        一段 JSON 文本，包含城市、观测时间、天气描述、气温、体感温度、湿度、风速。
    """
    import json
    from urllib.parse import quote
    from urllib.request import urlopen

    # Open-Meteo 返回的是 WMO 天气编码，翻译成中文，模型才看得懂
    code_zh = {
        0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "有雾", 48: "雾凇",
        51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨", 56: "冻毛毛雨", 57: "强冻毛毛雨",
        61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "强冻雨",
        71: "小雪", 73: "中雪", 75: "大雪", 77: "米雪",
        80: "小阵雨", 81: "阵雨", 82: "强阵雨", 85: "小阵雪", 86: "强阵雪",
        95: "雷阵雨", 96: "雷阵雨伴小冰雹", 99: "雷阵雨伴大冰雹",
    }

    try:
        # 第 1 步：地理编码 —— 把「北京」这种人类说法换成经纬度
        geo_params = f"name={quote(city)}&count=1&language=zh&format=json"
        with urlopen(
            f"https://geocoding-api.open-meteo.com/v1/search?{geo_params}", timeout=15
        ) as resp:
            places = json.loads(resp.read().decode("utf-8")).get("results") or []

        if not places:
            return json.dumps(
                {"error": f"找不到城市「{city}」，换成更常见的名称试试（如 北京 / Tokyo / London）"},
                ensure_ascii=False,
            )

        place = places[0]

        # 第 2 步：用经纬度查当前天气；timezone=auto 让时间按当地时间返回
        weather_params = (
            f"latitude={place['latitude']}&longitude={place['longitude']}"
            "&current=temperature_2m,apparent_temperature,relative_humidity_2m,"
            "weather_code,wind_speed_10m&timezone=auto"
        )
        with urlopen(
            f"https://api.open-meteo.com/v1/forecast?{weather_params}", timeout=15
        ) as resp:
            current = json.loads(resp.read().decode("utf-8"))["current"]

        return json.dumps(
            {
                "city": place["name"],
                "region": " ".join(filter(None, [place.get("country"), place.get("admin1")])),
                "observed_at": current["time"],
                "weather": code_zh.get(current["weather_code"], f"未知编码 {current['weather_code']}"),
                "temperature_c": current["temperature_2m"],
                "feels_like_c": current["apparent_temperature"],
                "humidity_pct": current["relative_humidity_2m"],
                "wind_kmh": current["wind_speed_10m"],
                "source": "Open-Meteo（免费公开接口，无需 API Key）",
            },
            ensure_ascii=False,
        )
    except Exception as exc:
        # 工具不要直接抛异常：把错误当成一条观察结果交回给模型，让它自己决定下一步
        return json.dumps({"error": f"查询天气失败：{exc}"}, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 第二部分：把工具交给 Agent
# ---------------------------------------------------------------------------


def build_agent() -> ToolCallingAgent:
    """组装 Agent：一个工具 + 一个模型 + 最多几步。"""
    model_id = os.getenv("WEATHER_AGENT_MODEL", "Qwen/Qwen2.5-72B-Instruct")

    # InferenceClientModel 会自动读取 HF_TOKEN 环境变量，走 Hugging Face 在线推理
    model = InferenceClientModel(model_id=model_id)

    return ToolCallingAgent(
        tools=[get_weather],
        model=model,
        max_steps=4,  # 最多思考 4 轮，防止死循环，也顺便控制成本
        verbosity_level=1,  # 打印每一步的思考与工具调用，学习时很有用
    )


def run_agent(question: str) -> None:
    """有 Key 的真实路径：完全由模型自己决定调不调工具、怎么调。"""
    print(f"[模式] 在线模型 + 真实工具\n[问题] {question}\n")
    agent = build_agent()
    answer = agent.run(question)
    print("\n=== 最终回答 ===")
    print(answer)


# ---------------------------------------------------------------------------
# 第三部分：无 Key 时的降级演示（ReAct 循环的"替身"）
# ---------------------------------------------------------------------------

# 仅用于演示：从问题里粗略识别城市。真正跑 Agent 时，这个参数是 LLM 自己抽出来的。
DEMO_CITIES = ["北京", "上海", "广州", "深圳", "杭州", "成都", "西安", "Tokyo", "London"]


def _guess_city(question: str) -> str:
    for name in DEMO_CITIES:
        if name in question:
            return name
    return "北京"


def run_offline_demo(question: str) -> None:
    """不调用大模型，但工具和天气数据都是真的，用来观察 ReAct 循环的形状。"""
    city = _guess_city(question)

    print("[模式] 无 Key —— 脚本化演示 ReAct 循环")
    print("[问题]", question)
    print(
        "\n提示：要接入真实大模型，请先设置环境变量（本示例用 Hugging Face 在线推理）：\n"
        "    export HF_TOKEN=hf_xxxxxxxxxxxxxxxxxxxx\n"
        "    # 可选：export WEATHER_AGENT_MODEL=Qwen/Qwen2.5-72B-Instruct\n"
        "  然后去掉 --demo 重新运行即可。\n"
    )

    # 第 1 轮：模型「想到」必须查实时数据，于是发出工具调用
    print("--- 第 1 轮 ---")
    print("Thought : 我不能凭记忆回答实时天气，需要调用 get_weather 工具。")
    print(f'Action  : get_weather(city="{city}")')

    observation = get_weather(city)  # 这里真的发起了两次网络请求
    print("Observation:", observation)

    data = json.loads(observation)

    # 第 2 轮：拿到观测后直接作答，不再调工具
    print("\n--- 第 2 轮 ---")
    print("Thought : 观测数据已经足够，可以直接作答并给出建议。")
    print("Action  : final_answer")

    if "error" in data:
        print("\n=== 最终回答 ===")
        print(f"查询失败：{data['error']}")
        return

    advice = "适合出门活动" if -5 <= data["temperature_c"] <= 30 and data["wind_kmh"] < 30 else "注意保暖或防风"
    print("\n=== 最终回答 ===")
    print(
        f"{data['city']}（{data['region']}）{data['observed_at']} 观测：{data['weather']}，"
        f"气温 {data['temperature_c']}°C（体感 {data['feels_like_c']}°C），"
        f"湿度 {data['humidity_pct']}%，风速 {data['wind_kmh']} km/h。"
        f"综合来看{advice}。"
    )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def main() -> None:
    args = sys.argv[1:]
    force_demo = "--demo" in args
    question = " ".join(a for a in args if a != "--demo").strip() or "北京现在天气怎么样？适合出门跑步吗？"

    if os.getenv("HF_TOKEN") and not force_demo:
        run_agent(question)
    else:
        run_offline_demo(question)


if __name__ == "__main__":
    main()
