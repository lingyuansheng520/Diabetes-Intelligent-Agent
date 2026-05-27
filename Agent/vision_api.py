"""Lightweight food vision API (no Chroma / health_tools import)."""
import asyncio
import base64
import json
from pathlib import Path
from urllib.parse import unquote, urlparse

from langchain_core.messages import AIMessage, HumanMessage

from config import client as llm_vision
from paths import BASE_DIR

try:
    from dotenv import load_dotenv
except ModuleNotFoundError:
    def load_dotenv():
        return False

load_dotenv(BASE_DIR / ".env")


async def image_url_for_model(image_url: str) -> str:
    if image_url.startswith("data:"):
        return image_url

    parsed = urlparse(image_url)
    if parsed.scheme in {"http", "https"}:
        if parsed.hostname in {"127.0.0.1", "localhost"} and parsed.path.startswith("/uploads/"):
            image_path = BASE_DIR.parent / unquote(parsed.path.lstrip("/"))
        else:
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


def parse_vision_json(content: str) -> dict:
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


async def analyze_food_image(image_url: str) -> dict:
    """Call Doubao vision and return vision_result + summary text."""
    image_data_uri = await image_url_for_model(image_url)
    prompt = (
        "你是一名营养识别助手。请识别图片中的主要食物，并估算总热量与碳水化合物。"
        "严格只返回 JSON，不要输出任何额外文字："
        '{"food_name":"食物名称","estimated_calories":123,"carbohydrates_g":45}'
    )
    msg = HumanMessage(content=[
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": image_data_uri}},
    ])
    print("[Vision] Sending base64 data to Doubao...")
    try:
        response = await asyncio.wait_for(llm_vision.ainvoke([msg]), timeout=60)
    except asyncio.TimeoutError:
        return {
            "vision_result": {},
            "summary": "图片识别超时：豆包视觉模型 60 秒内未返回结果。",
            "messages": [AIMessage(content="图片识别超时：豆包视觉模型 60 秒内未返回结果。")],
        }

    vision_result = parse_vision_json(response.content)
    summary = (
        "【图片识别结果】\n"
        f"- 食物名称: {vision_result['food_name']}\n"
        f"- 估算热量: {vision_result['estimated_calories']} kcal"
    )
    if vision_result.get("carbohydrates_g") is not None:
        summary += f"\n- 估算碳水: {vision_result['carbohydrates_g']} g"

    return {
        "vision_result": vision_result,
        "summary": summary,
        "messages": [AIMessage(content=summary)],
    }
