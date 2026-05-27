import asyncio
import aiosqlite
import base64
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlparse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.types import interrupt
from config import client as llm_vision
from config import llm as llm_text
import json
from health_tools import identify_food_from_image
from tavily import TavilyClient
try:
    from dotenv import load_dotenv
except ModuleNotFoundError:
    def load_dotenv():
        return False
import os

# 统一使用 state.py 中的 AgentState
from state import AgentState
from paths import BASE_DIR, DB_PATH

load_dotenv(BASE_DIR / ".env")
tavily = TavilyClient(api_key=os.getenv("TAVILY_API_KEY"))


async def _image_url_for_model(image_url: str) -> str:
    """Convert local uploaded image URLs/paths into base64 data URIs for vision LLMs."""
    if image_url.startswith("data:"):
        return image_url

    parsed = urlparse(image_url)
    if parsed.scheme in {"http", "https"}:
        is_localhost = parsed.hostname in {"127.0.0.1", "localhost"}
        if is_localhost and parsed.path.startswith("/uploads/"):
            image_path = BASE_DIR.parent / unquote(parsed.path.lstrip("/"))
        else:
            # Remote public URLs can still be passed through if the model provider can access them.
            return image_url

    elif image_url.startswith("/uploads/"):
        image_path = BASE_DIR.parent / image_url.lstrip("/")
    else:
        image_path = Path(image_url)
        if not image_path.is_absolute():
            image_path = BASE_DIR.parent / image_path

    suffix = image_path.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    img_bytes = await asyncio.to_thread(image_path.read_bytes)
    img_b64 = base64.b64encode(img_bytes).decode("utf-8")
    return f"data:{mime};base64,{img_b64}"


def _parse_vision_json(content: str) -> dict:
    clean = content.replace("```json", "").replace("```", "").strip()
    try:
        data = json.loads(clean)
        if isinstance(data, list):
            data = data[0] if data else {}
        carbs = data.get("carbohydrates_g") or data.get("carbs") or data.get("carbohydrates")
        return {
            "food_name": data.get("food_name") or data.get("name") or "未知食物",
            "estimated_calories": float(data.get("estimated_calories") or data.get("calories") or 0),
            "carbohydrates_g": float(carbs) if carbs is not None else None,
        }
    except Exception:
        return {"food_name": clean or "未知食物", "estimated_calories": 0.0, "carbohydrates_g": None}


async def propose_record(state: AgentState):
    """
    解析 record_blood_sugar 工具调用，提出待保存记录，但不写数据库。

    LangGraph 会在 interrupt() 处暂停，主循环通过
    Command(resume={"signal": "approve" | "reject"}) 恢复执行。
    只有 signal == "approve" 时，后续路由才会进入 save_record。
    """
    print("\n📦 [propose_record] 解析待记录血糖，等待人工审批")
    last_message = state["messages"][-1]

    if not hasattr(last_message, "tool_calls") or not last_message.tool_calls:
        return {"audit_feedback": "PASS"}

    tool_call = last_message.tool_calls[0]
    tid = tool_call.get("id") if isinstance(tool_call, dict) else tool_call.id
    name = tool_call.get("name") if isinstance(tool_call, dict) else tool_call.name
    args = tool_call.get("args") if isinstance(tool_call, dict) else tool_call.args

    if name != "record_blood_sugar":
        return {
            "messages": [ToolMessage(content="当前审批节点只处理血糖记录。", tool_call_id=tid)],
            "audit_feedback": "PASS",
            "record_decision": "reject",
        }

    pending_record = {
        "tool_call_id": tid,
        "user_id": args.get("user_id") or (state.get("user_profile") or {}).get("user_id"),
        "value": args.get("value"),
        "category": args.get("category"),
        "notes": args.get("notes", ""),
    }

    proposal = {
        "action": "record_blood_sugar",
        "details": pending_record,
        "question": (
            f"是否将 {pending_record['category']} 血糖 "
            f"{pending_record['value']} mmol/L 写入数据库？"
        ),
    }

    decision = interrupt(proposal)
    signal = decision.get("signal") if isinstance(decision, dict) else None
    if signal is None and isinstance(decision, dict):
        # 兼容之前主循环传入的 {"approved": true/false}
        signal = "approve" if decision.get("approved") else "reject"

    if signal != "approve":
        msg = (
            f"用户未批准写入：{pending_record['category']} 血糖 "
            f"{pending_record['value']}。该记录未保存。"
        )
        print(f"--- [人工审批] {msg}")
        return {
            "messages": [ToolMessage(content=msg, tool_call_id=tid)],
            "audit_feedback": "PASS",
            "pending_record": pending_record,
            "record_decision": "reject",
        }

    print("--- [人工审批] 已收到 approve 信号，准备进入 save_record")
    return {
        "pending_record": pending_record,
        "record_decision": "approve",
        "audit_feedback": "PASS",
    }


async def save_record(state: AgentState):
    """
    只在 record_decision == "approve" 后执行真正的数据库写入。
    """
    print("\n💾 [save_record] 写入已审批血糖记录")
    pending_record = state.get("pending_record") or {}
    tid = pending_record.get("tool_call_id")

    if state.get("record_decision") != "approve":
        msg = "未收到 approve 信号，跳过数据库写入。"
        return {"messages": [ToolMessage(content=msg, tool_call_id=tid)], "audit_feedback": "PASS"}

    users_id = pending_record.get("user_id")
    if not users_id:
        msg = "缺少 user_id，已拒绝写入血糖记录。"
        return {"messages": [ToolMessage(content=msg, tool_call_id=tid)], "audit_feedback": "PASS"}
    value = pending_record.get("value")
    category = pending_record.get("category")
    notes = pending_record.get("notes", "")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT INTO glucose_logs (user_id, value, category, log_time, notes) "
            "VALUES (?, ?, ?, ?, ?)",
            (users_id, value, category, now, notes),
        )
        await conn.commit()
        cursor = await conn.execute(
            "SELECT target_min, target_max FROM user_profiles WHERE user_id = ?",
            (users_id,),
        )
        row = await cursor.fetchone()
    print(f"--- [写库成功] {value} mmol/L ({category})")

    t_min, t_max = row if row else (4.4, 7.0)

    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 0.0
    status = "正常"
    if v < t_min:
        status = "偏低 📉"
    elif v > t_max:
        status = "偏高 📈"

    analysis_report = (
        "【系统自动分析报告】\n"
        "- 记录状态：已通过人工审批并存入数据库\n"
        f"- 测量数值：{value} mmol/L ({category})\n"
        f"- 目标区间：{t_min} - {t_max}\n"
        f"- 结论判断：您的血糖当前处于【{status}】状态。"
    )

    return {
        "messages": [ToolMessage(content=analysis_report, tool_call_id=tid)],
        "audit_feedback": "PASS",
    }


async def knowledge_learning_workflow(state: AgentState):
    print("\n🧠 [智能学习流启动]：正在通过互联网内化知识库...")

    # 1. 获取食物名称
    last_msg = state["messages"][-1]
    tool_call = last_msg.tool_calls[0]
    food_name = tool_call['args'].get('food_name')
    tid = tool_call['id']

    # 2. 【3.0 关键：优化搜索词】
    # 我们不仅要 GI，还要碳水含量，否则无法计算 GL
    from health_tools import tavily
    print(f"--- [1. 联网搜索] --- 关键词: {food_name}")
    search_query = f"{food_name} 的升糖指数 GI 值是多少？每100克含多少克碳水化合物？请给出具体数值。"
    search_res = await asyncio.to_thread(tavily.search, query=search_query, max_results=2)
    context = "\n".join([r['content'] for r in search_res['results']])

    # 3. 【3.0 关键：增强 JSON 提取逻辑】
    print(f"--- [2. 知识提取] --- 正在解析网页中的 GI 和 碳水数据...")
    extraction_prompt = f"""
    请从以下搜索结果中提取 '{food_name}' 的精准数据。
    搜索结果：{context}

    请严格只返回 JSON 格式，包含 gi, carb, category：
    {{
      "gi": 35, 
      "carb": 12.3, 
      "category": "水果"
    }}
    说明：gi 为升糖指数，carb 为每100克食物含有的碳水化合物克数。
    如果搜索结果没提到碳水，请根据你作为专家的常识给出一个合理估计值。
    """
    structured_res = await llm_text.ainvoke(extraction_prompt)

    # 解析 JSON
    try:
        clean_json = structured_res.content.replace("```json", "").replace("```", "").strip()
        data = json.loads(clean_json)
        gi_val = float(data.get("gi", 0))
        carb_val = float(data.get("carb", 0))  # 【新增】提取碳水
        category = data.get("category", "其他")
    except:
        gi_val, carb_val, category = 0, 0, "未知"

    # 4. 【3.0 关键：对应 4 列数据库结构】
    print(f"--- [3. 自动存盘] --- 存入本地库: {food_name} (GI:{gi_val}, 碳水:{carb_val}g)")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT OR REPLACE INTO food_gi_table (food_name, gi_value, carb_100g, category) VALUES (?, ?, ?, ?)",
            (food_name, gi_val, carb_val, category),
        )
        await conn.commit()

    # 5. 构造报告
    learning_report = (f"【系统内化成功】已联网获取并记录：\n"
                       f"- 食物: {food_name}\n"
                       f"- GI值: {gi_val}\n"
                       f"- 每100g碳水: {carb_val}g\n"
                       f"现在我可以为您计算该食物的 GL 值了。")

    return {
        "messages": [ToolMessage(content=learning_report, tool_call_id=tid)],
        "audit_feedback": "PASS"
    }




# 识别图像,计算GT值,并将其存入数据库中
async def vision_processing_workflow(state: AgentState):
    print("\n🚀 [工作流启动]：正在执行识菜-自动学习-分析一体化...")
    image_url = state.get("image_url")
    if image_url:
        try:
            image_data_uri = await _image_url_for_model(image_url)
        except Exception as exc:
            return {
                "messages": [AIMessage(content=f"图片读取失败：{exc}")],
                "audit_feedback": "PASS",
            }

        prompt = (
            "你是一名营养识别助手。请识别图片中的主要食物，并估算总热量与碳水化合物。"
            "严格只返回 JSON，不要输出任何额外文字："
            "{\"food_name\":\"食物名称\",\"estimated_calories\":123,\"carbohydrates_g\":45}"
        )
        msg = HumanMessage(content=[
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": image_data_uri}},
        ])
        print("[Vision] Sending base64 data to Doubao...")
        try:
            response = await asyncio.wait_for(llm_vision.ainvoke([msg]), timeout=30)
        except asyncio.TimeoutError:
            return {
                "messages": [AIMessage(content="图片识别超时：豆包视觉模型 30 秒内未返回结果。")],
                "audit_feedback": "PASS",
            }
        vision_result = _parse_vision_json(response.content)
        summary = (
            "【图片识别结果】\n"
            f"- 食物名称: {vision_result['food_name']}\n"
            f"- 估算热量: {vision_result['estimated_calories']} kcal"
        )
        if vision_result.get("carbohydrates_g") is not None:
            summary += f"\n- 估算碳水: {vision_result['carbohydrates_g']} g"
        return {
            "vision_result": vision_result,
            "messages": [AIMessage(content=summary)],
            "audit_feedback": "PASS",
        }

    last_msg = state["messages"][-1]
    tid = last_msg.tool_calls[0]['id']
    img_path = last_msg.tool_calls[0]['args'].get('image_path')
    user_id = last_msg.tool_calls[0]['args'].get('user_id') or (state.get("user_profile") or {}).get("user_id")
    if not user_id:
        return {"messages": [ToolMessage(content="缺少 user_id，无法保存图片饮食记录。", tool_call_id=tid)]}

    # 1. 调用豆包识菜
    raw_res = await identify_food_from_image.ainvoke({"image_path": img_path, "user_id": user_id})
    try:
        clean_json = raw_res.replace("```json", "").replace("```", "").strip()
        foods = json.loads(clean_json)
    except:
        return {"messages": [ToolMessage(content="视觉解析失败", tool_call_id=tid)]}

    total_gl = 0
    details = []

    async with aiosqlite.connect(DB_PATH) as conn:
        for item in foods:
            name, weight = item['name'], float(item['weight'])

            cursor = await conn.execute(
                "SELECT gi_value, carb_100g FROM food_gi_table WHERE food_name LIKE ?",
                (f"%{name}%",),
            )
            res = await cursor.fetchone()

            if not res:
                print(f"--- [发现新食物] --- 正在自动为 '{name}' 联网学习...")
                search_query = f"{name} 的升糖指数GI值和每100g碳水含量"
                search_res = await asyncio.to_thread(tavily.search, query=search_query, max_results=1)
                context = search_res['results'][0]['content'] if search_res['results'] else ""

                ext_prompt = f"根据内容: {context}, 提取{name}的gi和carb(每100g碳水), 只要JSON: {{\"gi\":xx, \"carb\":xx}}"
                ext_res = (await llm_text.ainvoke(ext_prompt)).content
                try:
                    ext_data = json.loads(ext_res.replace("```json", "").replace("```", "").strip())
                    gi, carb_100 = float(ext_data.get('gi', 50)), float(ext_data.get('carb', 15))
                    await conn.execute(
                        "INSERT OR REPLACE INTO food_gi_table (food_name, gi_value, carb_100g, category) VALUES (?, ?, ?, ?)",
                        (name, gi, carb_100, "自动学习"),
                    )
                except Exception:
                    gi, carb_100 = 50, 15
            else:
                gi, carb_100 = res

            gl = round((gi * carb_100 * weight) / 10000, 1)
            total_gl += gl

            await conn.execute(
                "INSERT INTO food_logs (user_id, food_name, weight_gram, gl_value, log_time) VALUES (?,?,?,?,?)",
                (user_id, name, weight, gl, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            )
            details.append(f"- {name}({weight}g): GI={gi}, GL={gl}")

        await conn.commit()

    report = f"【拍照分析报告】\n" + "\n".join(details) + f"\n\n一餐总GL：{round(total_gl, 1)}"
    return {"messages": [ToolMessage(content=report, tool_call_id=tid)], "audit_feedback": "PASS"}







