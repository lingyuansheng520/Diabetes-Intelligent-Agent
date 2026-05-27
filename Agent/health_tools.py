import os
import logging
# 强制 HuggingFace 走离线模式，避免每次启动都去 hf-mirror.com 发 HEAD 请求
# 必须在 import huggingface / langchain 相关包之前设置
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
os.environ.setdefault("CHROMA_TELEMETRY_ENABLED", "False")
logging.getLogger("chromadb.telemetry.product.posthog").disabled = True

import asyncio
import aiosqlite
from langchain_core.tools import tool
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from tavily import TavilyClient
try:
    from dotenv import load_dotenv
except ModuleNotFoundError:
    def load_dotenv():
        return False
from datetime import datetime, timedelta
import base64
from pathlib import Path
from langchain_core.messages import HumanMessage
from config import client
from langchain_chroma import Chroma
from langchain_huggingface import HuggingFaceEmbeddings
from chromadb.config import Settings
from paths import BASE_DIR, DB_PATH, VECTOR_DB_PATH
matplotlib.rcParams['font.sans-serif'] = ['SimHei']
matplotlib.rcParams['axes.unicode_minus'] = False
load_dotenv(BASE_DIR / ".env")
# 初始化 Tavily 客户端
tavily = TavilyClient(api_key=os.getenv("TAVILY_API_KEY"))
embeddings = HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")
# 加载我们刚才建好的数据库
vector_db = Chroma(
    persist_directory=VECTOR_DB_PATH,
    embedding_function=embeddings,
    client_settings=Settings(anonymized_telemetry=False),
)

@tool
async def search_food_gi_online(food_name: str):
    """
    当本地数据库查不到食物GI值时，调用此工具在互联网上实时搜索该食物的升糖指数。
    """
    print(f"--- [工具执行] --- 正在互联网搜索 '{food_name}' 的 GI 值...")

    # 构造专业的搜索指令
    query = f"{food_name} 的升糖指数 GI 值是多少？糖尿病患者建议食用吗？"

    try:
        # search_depth="advanced" 可以获得更精准的医学解释
        response = await asyncio.to_thread(
            tavily.search,
            query=query,
            search_depth="basic",
            max_results=2,
        )

        # 提取搜索结果的摘要
        search_results = "\n".join([res['content'] for res in response['results']])

        return f"【互联网实时搜索结果】：\n{search_results}\n\n请根据以上信息为用户提供建议。"
    except Exception as e:
        return f"联网搜索失败: {e}"
@tool
async def record_blood_sugar(value: float, category: str, user_id: str, notes: str = ""):
    """记录血糖。user_id:当前微信用户ID; value:数值; category:必须是'空腹','早餐后','午餐后','晚餐后','睡前'。"""
    print(f"--- [工具执行] --- 正在记录 {category} 血糖: {value}")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute(
                "INSERT INTO glucose_logs (user_id, value, category, log_time, notes) VALUES (?, ?, ?, ?, ?)",
                (user_id, value, category, now, notes),
            )
            await conn.commit()
        return f"成功写入数据库：{category}血糖 {value}"
    except Exception as e:
        return f"写入失败: {e}"


@tool
async def get_blood_sugar_history(user_id: str, limit: int = 5):
    """查询当前用户最近血糖记录。user_id:当前微信用户ID; limit:查询条数，如果用户只是想查询‘上一次’或者是类似意思的limit=1"""
    print(f"--- [工具执行] --- 正在查询历史记录")
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "SELECT value, category, log_time FROM glucose_logs WHERE user_id = ? ORDER BY log_time DESC LIMIT ?",
            (user_id, limit),
        )
        rows = await cursor.fetchall()
    if not rows: return "没有找到历史记录。"
    res = "历史记录：\n"
    for r in rows: res += f"- {r[2]} | {r[1]}: {r[0]} mmol/L\n"
    return res



@tool
async def get_user_health_target(user_id: str):
    """查询当前用户血糖目标。user_id:当前微信用户ID。"""
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "SELECT target_min, target_max FROM user_profiles WHERE user_id = ?",
            (user_id,),
        )
        row = await cursor.fetchone()
    t_min, t_max = row if row else (4.4, 7.0)
    return f"目标区间：{t_min} - {t_max} mmol/L"


@tool
async def generate_blood_sugar_chart(user_id: str, limit: int = 10):
    """生成当前用户高精度的血糖趋势折线图，包含数值标注。user_id:当前微信用户ID。"""
    print(f"--- [工具执行] --- 正在生成高精度趋势图...")
    query = """
            SELECT log_time, value, category \
            FROM (SELECT * \
                  FROM glucose_logs \
                  WHERE user_id = ? \
                  ORDER BY log_time DESC \
                  LIMIT ?) \
            ORDER BY log_time ASC \
            """
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(query, (user_id, limit))
        rows = await cursor.fetchall()
        cursor = await conn.execute("SELECT target_min, target_max FROM user_profiles WHERE user_id = ?", (user_id,))
        target = await cursor.fetchone()

    if not rows: return "数据不足，无法绘图。"

    # 数据转换与清理 (解决 float 与 str 冲突的关键)
    times = [f"{r[0][5:16]}\n({r[2]})" for r in rows]
    values = []
    for r in rows:
        try:
            values.append(float(r[1]))  # 强制转为 float
        except:
            values.append(0.0)

    t_min, t_max = target if target else (4.4, 7.0)

    file_name = "sugar_trend_pro.png"

    def _plot_chart():
        plt.figure(figsize=(12, 7))
        plt.plot(times, values, linestyle='-', color='#CCCCCC', alpha=0.5, zorder=1)

        for i, val in enumerate(values):
            color = 'red' if val > t_max or val < t_min else '#1f77b4'
            plt.scatter(times[i], val, color=color, s=100, edgecolors='white', zorder=3)
            plt.text(times[i], val + 0.15, f'{val:.1f}', ha='center', va='bottom',
                     fontsize=12, fontweight='bold', color=color)

        plt.axhspan(t_min, t_max, color='green', alpha=0.1, label='理想区间')
        plt.title('血糖波动高精度趋势图', fontsize=16)
        plt.ylabel('mmol/L')
        plt.grid(True, linestyle='--', alpha=0.5)
        plt.tight_layout()
        plt.savefig(file_name, dpi=120)
        plt.close()

    await asyncio.to_thread(_plot_chart)
    return f"趋势图已生成：'{file_name}'。最近数值：{values[-1]}。"


import re  # 导入正则，用来从“200g”里提取数字


@tool
async def record_food_intake(food_name: str, user_id: str, amount: str = "200g"):
    """
    记录当前用户的饮食情况，并自动计算 GL 值。
    :param food_name: 食物名称
    :param user_id: 当前微信用户ID
    :param amount: 摄入量（如：200g、一碗、300克）
    """
    print(f"--- [工具执行] --- 正在记录饮食: {food_name} ({amount})")

    # 1. 【新增逻辑】尝试从 amount 字符串中提取数字作为克数
    # 比如从 "200g" 或 "200克" 中提取出 200.0
    weight_val = 200.0  # 默认值
    match = re.search(r"(\d+\.?\d*)", amount)
    if match:
        weight_val = float(match.group(1))

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 2. 【核心联动】查询 GI 和 碳水含量来计算 GL
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute("SELECT gi_value, carb_100g FROM food_gi_table WHERE food_name LIKE ?", (f"%{food_name}%",))
        res = await cursor.fetchone()

        gl_calc = 0.0
        advice = ""
        if res:
            gi, carb_100 = res
            # 计算 GL = (GI * 碳水 * 重量) / 10000
            gl_calc = round((gi * carb_100 * weight_val) / 10000, 1)
            level = "高" if gi > 70 else "中" if gi > 55 else "低"
            advice = f"（GI:{gi}[{level}], 计算GL:{gl_calc}）"
        else:
            advice = "（数据库暂无该食物GI数据，无法计算GL）"

        try:
            await conn.execute("""
                        INSERT INTO food_logs
                            (user_id, food_name, amount_text, weight_gram, gl_value, log_time)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """, (user_id, food_name, amount, weight_val, gl_calc, now))
            await conn.commit()
        except Exception as e:
            print(f"写入失败: {e}")

    return f"已成功记录：{food_name} {amount}。{advice}"

# 在数据库里查询食物GI
@tool
async def query_food_gi(food_name: str):
    """
    查询本地数据库中食物的GI值、碳水含量及类别。
    如果本地库没有，AI应当调用 search_food_gi_online 工具。
    """
    print(f"--- [工具执行] --- 正在本地库检索食物百科: {food_name}")

    # 1. 升级查询语句：增加 carb_100g 和 category
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute("""
                    SELECT gi_value, carb_100g, category
                    FROM food_gi_table
                    WHERE food_name LIKE ?
                    """, (f"%{food_name}%",))
        res = await cursor.fetchone()

    if res:
        gi, carb, cat = res
        # 计算一个基准 GL（以100g为单位）供 AI 参考
        gl_100 = round((gi * carb) / 100, 1)

        level = "高" if gi > 70 else "中" if gi > 55 else "低"

        # 返回一个内容极其丰富的“情报”，让 AI 更有话可说
        return (f"【本地数据库记录】\n"
                f"- 食物名称: {food_name} ({cat})\n"
                f"- 升糖指数(GI): {gi} ({level}GI)\n"
                f"- 碳水含量: {carb}g/100g\n"
                f"- 基准血糖负荷(GL): {gl_100} (每100g)\n"
                f"数据完整，您可以直接根据此信息为用户提供建议。")
    else:
        # 2. 引导 AI 走联网搜索流程
        return (f"【本地库暂无数据】\n"
                f"抱歉，本地数据库中没有关于 '{food_name}' 的详细营养数据。\n"
                f"请立即调用 'search_food_gi_online' 工具进行联网查询。")


@tool
async def get_recent_food_intake(user_id: str, limit_minutes: int = 15):
    """
    查询当前用户最近一次用餐的内容。它会自动合并短时间内记录的多个食物（如鸡腿和米饭）。
    """
    print(f"--- [工具执行] --- 正在检索最近 {limit_minutes} 分钟内的用餐记录...")

    # 1. 先找到全表最后一条记录的时间（以此作为“当前用餐”的基准点）
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            "SELECT log_time FROM food_logs WHERE user_id = ? ORDER BY log_time DESC LIMIT 1",
            (user_id,),
        )
        last_res = await cursor.fetchone()

        if not last_res:
            return "数据库中还没有您的饮食记录。"

        # 2. 计算时间窗口：最后一条记录的时间往前回溯 15 分钟
        last_time_str = last_res[0]
        last_time_dt = datetime.strptime(last_time_str, "%Y-%m-%d %H:%M:%S")
        start_time_dt = last_time_dt - timedelta(minutes=limit_minutes)
        start_time_str = start_time_dt.strftime("%Y-%m-%d %H:%M:%S")

        # 3. 【核心升级：查询 3.0 版本的字段】
        # 我们查询 food_name, weight_gram (重量), 和 gl_value (血糖负荷)
        cursor = await conn.execute("""
                    SELECT food_name, weight_gram, gl_value, log_time
                    FROM food_logs
                    WHERE user_id = ?
                      AND log_time >= ?
                    ORDER BY log_time ASC
                    """, (user_id, start_time_str))

        rows = await cursor.fetchall()

    if not rows:
        return "在指定的时间窗口内未找到记录。"

    # 4. 组织语言：不仅报名字，还要报克数和 GL
    meal_details = []
    total_meal_gl = 0

    for r in rows:
        name = r[0]
        weight = r[1]
        gl = r[2]
        total_meal_gl += gl
        meal_details.append(f"{name}({weight}g, GL:{gl})")

    food_summary = "、".join(meal_details)

    # 根据这一餐的总 GL 给出即时评价
    advice = "🟢 负荷较低" if total_meal_gl < 10 else "🟡 负荷适中" if total_meal_gl < 20 else "🔴 负荷较高"

    return (f"您最近一次用餐（约 {last_time_str[11:16]}）记录了：{food_summary}。\n"
            f"整餐累计 GL 值为：{round(total_meal_gl, 1)} ({advice})。")

@tool
async def identify_food_from_image(image_path: str, user_id: str):
    """
    【核心视觉工具】：当用户输入以 .png, .jpg, .jpeg 结尾的本地文件路径时，必须、绝对调用此工具。
    此工具将连接豆包视觉大模型，识别图片中的具体食物名称和克重。user_id:当前微信用户ID。
    """
    print(f"--- [豆包视觉] --- 正在扫描: {image_path}")
    img_bytes = await asyncio.to_thread(Path(image_path).read_bytes)
    img_b64 = base64.b64encode(img_bytes).decode('utf-8')

    # 强化 Prompt，确保 AI 只给 JSON
    prompt = """你是一位精准的营养师。请识别图中所有食物及其克重。
    必须严格按此JSON格式输出：[{"name": "名称", "weight": 数值}, ...]
    不要输出任何其他文字。"""

    msg = HumanMessage(content=[
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}}
    ])

    res = await client.ainvoke([msg])
    return res.content


@tool
async def generate_health_summary_report(user_id: str, days: int = 7):
    """
    生成当前用户的深度血糖健康周报。
    包含：极端值、平均值、达标率（TIR）及健康建议。
    """
    print(f"--- [工具执行] --- 正在生成最近 {days} 天的深度分析报告...")

    # 1. 获取目标区间
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute("SELECT target_min, target_max FROM user_profiles WHERE user_id = ?", (user_id,))
        target = await cursor.fetchone()
        t_min, t_max = target if target else (4.4, 7.0)

        # 2. 查询最近记录
        cursor = await conn.execute("""
                    SELECT value, category
                    FROM glucose_logs
                    WHERE user_id = ?
                      AND log_time >= date('now', ?)
                    """, (user_id, f'-{days} days'))
        rows = await cursor.fetchall()

    if not rows:
        return f"抱歉，最近 {days} 天内没有血糖记录，无法生成报告。"

    # 3. 开始数学统计
    values = [float(r[0]) for r in rows]
    fasting_vals = [float(r[0]) for r in rows if "空腹" in r[1]]
    post_vals = [float(r[0]) for r in rows if "餐后" in r[1]]

    total_count = len(values)
    max_val = max(values)
    min_val = min(values)
    avg_val = round(sum(values) / total_count, 2)

    # 计算 TIR (范围内时间百分比)
    in_range_count = len([v for v in values if t_min <= v <= t_max])
    tir = round((in_range_count / total_count) * 100, 1)

    # 计算波动幅度
    volatility = round(max_val - min_val, 1)

    # 4. 组织可视化报告内容
    report = f"""
    📊 【糖尿病健康管理周报 (最近{days}天)】
    --------------------------------------
    核心数据统计：
    - 记录总数：{total_count} 次
    - 最高值：{max_val} mmol/L {'(⚠️过高)' if max_val > 10 else ''}
    - 最低值：{min_val} mmol/L {'(⚠️风险)' if min_val < 3.9 else ''}
    - 全天平均值：{avg_val} mmol/L

    分类平均值：
    - 空腹平均：{round(sum(fasting_vals) / len(fasting_vals), 2) if fasting_vals else '暂无'}
    - 餐后平均：{round(sum(post_vals) / len(post_vals), 2) if post_vals else '暂无'}

    健康评估指标：
    - 血糖达标率(TIR)：{tir}%
    - 血糖波动幅度：{volatility} mmol/L
    --------------------------------------
    💡 综合评价：
    {"您的血糖控制非常完美，继续保持！" if tir > 80 and volatility < 4 else
    "血糖控制一般，存在一定程度的波动，请注意调整饮食。" if tir > 50 else
    "警告：血糖达标率过低，波动巨大，建议立即咨询医生并检查用药。"}
    """

    return report


@tool
async def query_medical_guidelines(question: str):
    """
    当用户询问复杂的病理问题、用药原理或需要权威医学依据、运动建议时，调用此工具。
    """
    print(f"--- [RAG 检索] --- 正在查阅权威指南: {question}")

    # 寻找最相似的 3 个知识片段
    if hasattr(vector_db, "asimilarity_search"):
        docs = await vector_db.asimilarity_search(question, k=3)
    else:
        docs = await asyncio.to_thread(vector_db.similarity_search, question, k=3)

    context = "\n\n".join([doc.page_content for doc in docs])
    return f"【权威指南参考资料】：\n{context}"


# 用药记录解析 + 入库
@tool
async def save_medication_from_text(text: str, user_id: str):
    """
    支持口语示例：
    - 吃了二甲双胍 500mg
    - 早上打了12单位胰岛素
    - 饭前吃半片格列美脲
    - 8点服用阿卡波糖
    """
    text = text.strip()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 匹配药名 + 剂量
    pattern = r"(二甲双胍|胰岛素|格列美脲|格列齐特|阿卡波糖|拜唐苹).*?(\d+\.?\d*)?(mg|毫克|单位|片|半片)?"
    match = re.search(pattern, text, re.I)

    if not match:
        return {"success": False, "msg": "未识别到用药信息"}

    drug_name = match.group(1)
    dosage = (match.group(2) or "") + (match.group(3) or "")
    dosage = dosage.strip() or "常规剂量"

    # 入库
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute('''
            INSERT INTO medication_logs
            (user_id, drug_name, dosage, take_time, notes)
            VALUES (?, ?, ?, ?, ?)
        ''', (user_id, drug_name, dosage, now, ""))
        await conn.commit()

    return {
        "success": True,
        "msg": "用药记录已保存",
        "data": {"drug_name": drug_name, "dosage": dosage, "time": now}
    }


#  运动记录解析 + 入库
@tool
async def save_exercise_from_text(text: str, user_id: str):
    """
    支持口语示例：
    - 散步30分钟
    - 慢跑20分钟
    - 游泳45分钟
    - 瑜伽15分钟
    - 骑车60分钟
    """
    text = text.strip()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 匹配运动类型 + 时长
    pattern = r"(散步|慢跑|游泳|瑜伽|骑车|跳绳|健身|快走|力量训练).*?(\d+).*?(分钟|min)?"
    match = re.search(pattern, text, re.I)

    if not match:
        return {"success": False, "msg": "未识别到运动信息"}

    exercise_type = match.group(1)
    duration_min = int(match.group(2))
    intensity = "中等"  # 默认中等强度

    # 入库
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute('''
            INSERT INTO exercise_logs
            (user_id, exercise_type, duration_min, exercise_time, intensity, notes)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (user_id, exercise_type, duration_min, now, intensity, ""))
        await conn.commit()

    return {
        "success": True,
        "msg": "运动记录已保存",
        "data": {"type": exercise_type, "duration": duration_min, "time": now}
    }