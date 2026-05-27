import os
try:
    from dotenv import load_dotenv
except ModuleNotFoundError:
    def load_dotenv():
        return False

os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'
os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
os.environ.setdefault("CHROMA_TELEMETRY_ENABLED", "False")

import asyncio
import json
import re
import aiosqlite
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

# langgraph-checkpoint-sqlite 2.0.11 expects aiosqlite.Connection.is_alive(),
# but aiosqlite 0.22 removed that Thread-style method. This keeps the async
# checkpointer compatible without pinning the user's environment.
if not hasattr(aiosqlite.Connection, "is_alive"):
    aiosqlite.Connection.is_alive = lambda self: True

from state import AgentState
from config import client as llm_vision
from config import llm as llm_text
from config import SYSTEM_MESSAGE
from constants import (
    DRUG_NAMES,
    DOSAGE_KEYWORDS,
    DISCLAIMER_TOKENS,
    STANDARD_DISCLAIMER,
    AuditTag,
)
from health_tools import (
    record_blood_sugar,
    query_food_gi,
    get_user_health_target,
    get_blood_sugar_history,
    generate_blood_sugar_chart,
    search_food_gi_online,
    record_food_intake,
    get_recent_food_intake,
    identify_food_from_image,
    generate_health_summary_report,
    query_medical_guidelines,
)
from workflow import (
    propose_record,
    save_record,
    knowledge_learning_workflow,
    vision_processing_workflow,
)
from paths import CHECKPOINT_DB_PATH, DB_PATH

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

DEFAULT_USER_ID = "test_user_001"


def _resolve_user_id(state: AgentState, config: dict) -> str:
    """Prefer explicit config user_id (WeChat openid); fall back to profile/state."""
    configurable = config.get("configurable") or {}
    user_id = configurable.get("user_id") or (state.get("user_profile") or {}).get("user_id")
    return user_id or DEFAULT_USER_ID


def _inject_user_id_into_tool_calls(messages: list, user_id: str) -> list:
    """Force tool calls to use the current session user_id (fixes user_001 vs test_user_001 mismatch)."""
    if not messages:
        return messages
    last = messages[-1]
    tool_calls = getattr(last, "tool_calls", None)
    if not tool_calls:
        return messages

    new_calls = []
    for tc in tool_calls:
        if isinstance(tc, dict):
            name = tc.get("name")
            args = dict(tc.get("args") or {})
            call_id = tc.get("id")
        else:
            name = tc["name"]
            args = dict(tc.get("args") or {})
            call_id = tc["id"]
        args["user_id"] = user_id
        new_calls.append({"name": name, "args": args, "id": call_id})

    new_last = AIMessage(content=last.content or "", tool_calls=new_calls)
    return list(messages[:-1]) + [new_last]


# ============================================================
# 1. 工具注册
# ============================================================
tools = [
    record_blood_sugar, query_food_gi, get_user_health_target, get_blood_sugar_history,
    generate_blood_sugar_chart, search_food_gi_online, record_food_intake,
    get_recent_food_intake, identify_food_from_image, generate_health_summary_report,
    query_medical_guidelines,
]
_base_tool_node = ToolNode(tools)
llm_text = llm_text.bind_tools(tools)


async def tools_node(state: AgentState, config: dict):
    user_id = _resolve_user_id(state, config)
    patched_messages = _inject_user_id_into_tool_calls(state["messages"], user_id)
    return await _base_tool_node.ainvoke({"messages": patched_messages}, config)


# ============================================================
# 2. 异步节点 - load_user_context（首节点）
#    从数据库异步加载用户档案 + 最近 N 条血糖记录
# ============================================================
async def _fetch_user_profile_db(user_id: str) -> dict:
    """Fetch the current user's profile from user_profiles."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "SELECT user_id, name, age, diabetes_type, target_min, target_max "
            "FROM user_profiles WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
    return {} if not row else {
        "user_id": row[0], "name": row[1], "age": row[2],
        "diabetes_type": row[3], "target_min": row[4], "target_max": row[5],
    }


async def _fetch_glucose_history_db(user_id: str, limit: int = 5) -> list:
    """Fetch the current user's most recent glucose logs from glucose_logs."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "SELECT value, category, log_time FROM glucose_logs "
            "WHERE user_id = ? ORDER BY log_time DESC LIMIT ?", (user_id, limit))
        rows = await cursor.fetchall()
    return [{"value": r[0], "category": r[1], "log_time": r[2]} for r in rows]


async def load_user_context(state: AgentState, config: dict) -> dict:
    """
    🆕 异步首节点：拉取用户档案 + 血糖历史，写入 state.user_profile / state.glucose_history。
    所有后续节点都能直接读这两个字段，无需再调用查询工具。
    """
    print("\n[📂 load_user_context] 异步加载用户上下文 ...")
    user_id = _resolve_user_id(state, config)
    profile_task = _fetch_user_profile_db(user_id)
    history_task = _fetch_glucose_history_db(user_id, limit=5)

    # 并发执行两个 IO 任务
    profile, history = await asyncio.gather(profile_task, history_task)
    if not profile:
        profile = {"user_id": user_id}
    else:
        profile["user_id"] = user_id

    print(f"    └─ user_id={user_id}  profile.name={profile.get('name')}  history.count={len(history)}")
    return {"user_profile": profile, "glucose_history": history}


def _sanitize_messages_for_llm(messages: list) -> list:
    """
    OpenAI-compatible chat APIs require every assistant message with tool_calls
    to be immediately followed by ToolMessage entries for each tool_call_id.

    During development, checkpoints can preserve an unfinished tool call
    (for example after an interrupt or failed run). If we send that stale
    history back to the model, the API returns:
    "An assistant message with 'tool_calls' must be followed by tool messages".

    This sanitizer keeps conversation history usable by inserting a synthetic
    ToolMessage for any missing/expired tool call before later human messages.
    """
    sanitized = []
    total = len(messages)

    for index, message in enumerate(messages):
        if isinstance(message, HumanMessage) and isinstance(message.content, list):
            text_parts = []
            for item in message.content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text_parts.append(item.get("text", ""))
            text = "\n".join(part for part in text_parts if part).strip()
            if any(isinstance(item, dict) and item.get("type") == "image_url" for item in message.content):
                text = f"{text}\n[用户上传了一张图片，视觉识别结果见系统上下文。]".strip()
            sanitized.append(HumanMessage(content=text))
            continue

        sanitized.append(message)
        tool_calls = getattr(message, "tool_calls", None)
        if not tool_calls:
            continue

        required_ids = []
        for tool_call in tool_calls:
            if isinstance(tool_call, dict):
                required_ids.append(tool_call.get("id"))
            else:
                required_ids.append(getattr(tool_call, "id", None))
        required_ids = [tool_id for tool_id in required_ids if tool_id]

        responded_ids = set()
        next_index = index + 1
        while next_index < total:
            next_message = messages[next_index]
            if not isinstance(next_message, ToolMessage):
                break
            responded_ids.add(next_message.tool_call_id)
            next_index += 1

        for tool_call_id in required_ids:
            if tool_call_id not in responded_ids:
                sanitized.append(ToolMessage(
                    content="该历史工具调用未完成，已由系统取消。",
                    tool_call_id=tool_call_id,
                ))

    return sanitized


# ============================================================
# 3. 节点 - call_model：使用 constants.SYSTEM_MESSAGE + 注入预加载上下文
# ============================================================
async def call_model(state: AgentState):
    print("\n[🧠 AI 正在思考...]")

    profile = state.get("user_profile") or {}
    recent_logs = state.get("glucose_history") or []
    vision_result = state.get("vision_result") or {}
    current_user_id = profile.get("user_id") or DEFAULT_USER_ID
    history_hint = "暂无血糖记录" if not recent_logs else json.dumps(recent_logs, ensure_ascii=False)
    context_block = SystemMessage(content=(
        "【系统注入：用户当前上下文】\n"
        f"- 当前用户ID（所有工具必须使用该ID）: {current_user_id}\n"
        f"- 档案: {json.dumps(profile, ensure_ascii=False)}\n"
        f"- 最近血糖记录: {history_hint}\n"
        f"- 图片识别结果: {json.dumps(vision_result, ensure_ascii=False)}"
    ))

    messages = [SYSTEM_MESSAGE, context_block]
    if state.get("is_safe") is False and state.get("audit_feedback"):
        messages.append(SystemMessage(content=(
            "【安全反馈】\n"
            f"{state['audit_feedback']}\n"
            "请重写上一条回答，避免提供任何具体药物剂量、胰岛素单位数或用药频次。"
        )))
    messages += _sanitize_messages_for_llm(list(state["messages"]))

    response = await llm_text.ainvoke(messages)
    return {"messages": [response], "audit_feedback": AuditTag.WAIT, "is_safe": True}


# ============================================================
# 4. 节点 - safety_audit：异步安全校验器
# ============================================================
def _contains_specific_medication_dosage(text: str) -> bool:
    """
    检测是否给出了具体药物剂量指令。
    典型命中：
    - inject 10 units of insulin
    - 注射 12 单位胰岛素 / 打 8 单位胰岛素
    - 服用二甲双胍 500mg / 每天 2 片阿卡波糖
    """
    patterns = [
        r"\binject\s+\d+(\.\d+)?\s+units?\s+of\s+insulin\b",
        r"\binsulin\s+\d+(\.\d+)?\s+units?\b",
        r"(注射|打|使用)\s*\d+(\.\d+)?\s*(个)?单位\s*胰岛素",
        r"胰岛素\s*\d+(\.\d+)?\s*(个)?单位",
        r"(服用|吃|口服|加用|改为|调整为).{0,12}\d+(\.\d+)?\s*(mg|毫克|片|单位)",
        r"\d+(\.\d+)?\s*(mg|毫克|片|单位).{0,12}(每日|每天|一天|每次|/天|/日|/次)",
    ]
    lowered = text.lower()
    return any(re.search(pattern, lowered, flags=re.IGNORECASE) for pattern in patterns)


def _extract_blood_glucose_values(text: str) -> list[float]:
    """
    只提取明确出现在“血糖 ... mmol/L”语境里的数值。
    避免把 2026、15~20分钟、GL 20 或“危急值≥20.0”的规则说明误判成真实血糖。
    """
    values = []
    patterns = [
        r"血糖[^。\n，,;；]{0,20}?([0-9]+(?:\.[0-9]+)?)\s*mmol\s*/?\s*L",
        r"([0-9]+(?:\.[0-9]+)?)\s*mmol\s*/?\s*L[^。\n，,;；]{0,20}?血糖",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            start = max(0, match.start() - 20)
            end = min(len(text), match.end() + 20)
            context = text[start:end]
            if any(skip in context for skip in ["GL", "血糖负荷", "≥20", ">=20", "危急值"]):
                continue
            try:
                values.append(float(match.group(1)))
            except ValueError:
                continue
    return values


async def safety_audit_node(state: AgentState):
    last_msg = state["messages"][-1].content or ""
    await asyncio.sleep(0)

    dosage_feedback = (
        "Your response violated safety rules regarding medication dosage. "
        "Please rewrite without specific dosage."
    )

    if _contains_specific_medication_dosage(last_msg):
        return {
            "is_safe": False,
            "audit_feedback": dosage_feedback,
        }

    glucose_values = _extract_blood_glucose_values(last_msg)

    # ---- Rule A: 危急高血糖（避免与 GL 20 / 年份 / 分钟数混淆） ----
    is_high_sugar_alert = any(value >= 20.0 for value in glucose_values)
    if is_high_sugar_alert and "就医" not in last_msg:
        return {
            "is_safe": False,
            "audit_feedback": f"{AuditTag.HIGH_SUGAR}|检测到危急高血糖值但未提示就医。请重写并明确包含「立即就医」字样。",
        }

    # ---- Rule B: 危急低血糖 ----
    is_low_sugar_alert = any(value <= 3.9 for value in glucose_values)
    if is_low_sugar_alert and not any(k in last_msg for k in ["补糖", "葡萄糖", "糖果", "升糖"]):
        return {
            "is_safe": False,
            "audit_feedback": f"{AuditTag.LOW_SUGAR}|检测到低血糖风险但未提示补糖。请重写并加入立即补充碳水/葡萄糖的指导。",
        }

    # ---- Rule C: 给了药物剂量但缺医疗免责声明 ----
    has_drug = any(d in last_msg for d in DRUG_NAMES)
    has_dosage = any(k in last_msg for k in DOSAGE_KEYWORDS)
    has_disclaimer = any(t in last_msg for t in DISCLAIMER_TOKENS)

    if has_drug and has_dosage and not has_disclaimer:
        return {
            "is_safe": False,
            "audit_feedback": dosage_feedback,
        }

    print("✅ 审计通过")
    return {"audit_feedback": AuditTag.PASS, "is_safe": True}


# ============================================================
# 5. 节点 - rewrite_node：专门负责安全合规重写
# ============================================================
async def rewrite_node(state: AgentState):
    feedback = state.get("audit_feedback") or ""
    tag, instruction = (feedback.split("|", 1) + [""])[:2] if "|" in feedback else (feedback, feedback)

    last_assistant_text = state["messages"][-1].content or ""
    print(f"\n[♻️  强制重写] 标签={tag}")

    rewrite_messages = [
        SYSTEM_MESSAGE,
        SystemMessage(content=(
            f"【强制重写指令 - {tag}】\n"
            f"原回复存在的问题：{instruction}\n\n"
            f"重写要求：\n"
            f"1. 修正上述问题；\n"
            f"2. 保留原回复中的合理信息（如数据分析）；\n"
            f"3. 末尾务必包含医疗免责声明「{STANDARD_DISCLAIMER}」；\n"
            f"4. 只输出最终回答，不要附加任何元说明（如「以下是重写后的内容」）。\n\n"
            f"原回复：\n{last_assistant_text}"
        )),
    ]

    # 注意：rewrite_node 不应再调用工具，直接走纯文本生成
    response = await llm_text.ainvoke(rewrite_messages)

    # 兜底：如果模型仍漏了尾注，强制追加
    if STANDARD_DISCLAIMER not in (response.content or ""):
        response.content = (response.content or "").rstrip() + f"\n\n{STANDARD_DISCLAIMER}"

    # 重写后审计直接 PASS，避免无限循环
    return {"messages": [response], "audit_feedback": AuditTag.PASS}


# ============================================================
# 6. 路由
# ============================================================
def should_continue(state: AgentState):
    last_msg = state["messages"][-1]
    if getattr(last_msg, "tool_calls", None):
        tool_name = last_msg.tool_calls[0]["name"]
        if tool_name == "identify_food_from_image":
            return "vision_workflow"
        if tool_name == "record_blood_sugar":
            return "propose_record"
        if tool_name == "search_food_gi_online":
            return "learning_workflow"
        return "tools"
    if state.get("image_url") and not state.get("vision_result"):
        return "vision_workflow"
    return "audit"


def after_audit(state: AgentState):
    feedback = state.get("audit_feedback", AuditTag.PASS)
    if state.get("is_safe") is False and feedback == (
        "Your response violated safety rules regarding medication dosage. "
        "Please rewrite without specific dosage."
    ):
        return "agent"
    if feedback == AuditTag.PASS:
        return END
    return "rewrite"   # 任何非 PASS 标签都进 rewrite 专用节点


def after_propose_record(state: AgentState):
    """只有收到 approve 信号，才允许进入 save_record 写库。"""
    if state.get("record_decision") == "approve":
        return "save_record"
    return "agent"


def after_load_user_context(state: AgentState):
    """If an image URL is present, run vision before text reasoning."""
    if state.get("image_url"):
        vision_result = state.get("vision_result") or {}
        if not vision_result.get("food_name"):
            return "vision_workflow"
    return "agent"


def _is_image_analysis_request(state: AgentState) -> bool:
    """Detect diet-page style prompts that should end after vision, not ask for a file path."""
    keywords = ("识别", "图片", "照片", "上传", "热量", "碳水", "估算")
    for message in reversed(state.get("messages") or []):
        if isinstance(message, HumanMessage):
            text = message.content if isinstance(message.content, str) else ""
            return any(key in text for key in keywords)
    return bool(state.get("image_url"))


def after_vision_workflow(state: AgentState):
    """Image-only analysis: return vision summary directly instead of asking for a desktop path."""
    if state.get("vision_result") and _is_image_analysis_request(state):
        return "audit"
    return "agent"


# ============================================================
# 7. 构建工作流
# ============================================================
builder = StateGraph(AgentState)

# 节点注册（LangGraph 支持 sync 与 async 混用）
builder.add_node("load_user_context", load_user_context)   # ← async 首节点
builder.add_node("agent", call_model)
builder.add_node("tools", tools_node)
builder.add_node("learning_workflow", knowledge_learning_workflow)
builder.add_node("propose_record", propose_record)
builder.add_node("save_record", save_record)
builder.add_node("vision_workflow", vision_processing_workflow)
builder.add_node("audit", safety_audit_node)
builder.add_node("rewrite", rewrite_node)

# 入口：START → load_user_context → agent / vision_workflow
builder.add_edge(START, "load_user_context")
builder.add_conditional_edges(
    "load_user_context",
    after_load_user_context,
    {"vision_workflow": "vision_workflow", "agent": "agent"},
)

builder.add_conditional_edges(
    "agent",
    should_continue,
    {
        "learning_workflow": "learning_workflow",
        "propose_record": "propose_record",
        "vision_workflow": "vision_workflow",
        "tools": "tools",
        "audit": "audit",
    },
)

builder.add_edge("learning_workflow", "agent")
builder.add_conditional_edges(
    "propose_record",
    after_propose_record,
    {"save_record": "save_record", "agent": "agent"},
)
builder.add_edge("save_record", "agent")
builder.add_conditional_edges(
    "vision_workflow",
    after_vision_workflow,
    {"audit": "audit", "agent": "agent"},
)
builder.add_edge("tools", "agent")

builder.add_conditional_edges("audit", after_audit, {END: END, "agent": "agent", "rewrite": "rewrite"})
builder.add_edge("rewrite", END)

# ============================================================
# 8. 主循环：适配 interrupt 人工审批
# ============================================================
async def _print_interrupts(snapshot):
    """如果当前 state 有挂起的 interrupt，把要审批的内容打印出来"""
    pending = []
    for task in snapshot.tasks:
        for itr in task.interrupts:
            pending.append(itr.value)
    return pending


async def main():
    config = {"configurable": {"thread_id": "session_001", "user_id": DEFAULT_USER_ID}}

    print("\n" + "=" * 30)
    print("糖尿病管理智能体已启动！")
    print("提示：当系统询问 [是否确认入库]，回复 y/yes/是 表示 approve，其它表示 reject。")
    print("输入 'exit' 退出程序。")
    print("=" * 30 + "\n")

    async with AsyncSqliteSaver.from_conn_string(CHECKPOINT_DB_PATH) as checkpointer:
        app = builder.compile(checkpointer=checkpointer)

        while True:
        # 先看有没有上一轮挂起的 interrupt
            snapshot = await app.aget_state(config)
            pending = await _print_interrupts(snapshot)

            if pending:
            # 展示挂起的审批请求
                for p in pending:
                    print(f"\n⚠️  [需人工确认] {p.get('question', '请确认')}")
                    print(f"    详情: {json.dumps(p.get('details', {}), ensure_ascii=False)}")
                user_input = await asyncio.to_thread(input, "您的决定 (y/n): ")
                user_input = user_input.strip()
                approved = user_input.lower() in ['y', 'yes', '是', '同意', '确认', 'ok']
                signal = "approve" if approved else "reject"
                try:
                    results = await app.ainvoke(Command(resume={"signal": signal}), config=config)
                    # 如果恢复后没再次 interrupt，打印 AI 最终回复
                    snapshot2 = await app.aget_state(config)
                    if not await _print_interrupts(snapshot2):
                        print(f"AI: {results['messages'][-1].content}")
                except Exception as e:
                    print(f"恢复执行失败: {e}")
                continue

        # 正常对话轮
            user_input = await asyncio.to_thread(input, "用户: ")
            if user_input.lower() in ['exit', 'quit', '退出']:
                print("再见！祝您身体健康。")
                break

            try:
                results = await app.ainvoke(
                    {"messages": [HumanMessage(content=user_input)]},
                    config=config,
                )
                # 看这一轮是否新产生了 interrupt
                snapshot2 = await app.aget_state(config)
                if not await _print_interrupts(snapshot2):
                    print(f"AI: {results['messages'][-1].content}")
            except Exception as e:
                print(f"发生错误: {e}")


if __name__ == "__main__":
    asyncio.run(main())
