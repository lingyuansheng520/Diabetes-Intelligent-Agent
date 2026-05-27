"""
LangGraph Agent 全局状态定义。
所有节点 / workflow 必须从这里 import AgentState，确保字段统一。
"""
from typing import Annotated, Any, Dict, List, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict, total=False):
    """
    糖尿病管理 Agent 的状态容器。

    字段说明：
        - messages         : 多轮对话历史（LangGraph 自动累加）
        - audit_feedback   : 安全审计节点返回的标签或修正指令
        - user_profile     : 用户档案（由 load_user_context 节点预填）
                             形如 {"user_id": "user_001", "name": "...", "age": 45,
                                    "diabetes_type": "2型", "target_min": 4.4, "target_max": 7.0}
        - glucose_history  : 最近 N 条血糖记录（由 load_user_context 节点预填）
                             形如 [{"value": 6.5, "category": "空腹", "log_time": "..."}, ...]
        - pending_record   : 等待人工审批的血糖记录草稿，由 propose_record 生成
        - record_decision  : 人工审批结果，"approve" 时 save_record 才会写库
        - is_safe          : 审计节点的安全判断；False 时通过条件边回到 Agent 重写
        - image_url        : 小程序上传后传入的图片 URL/本地路径
        - vision_result    : 视觉工作流识别结果，如 {"food_name": "...", "estimated_calories": 123}
    """
    messages: Annotated[List[BaseMessage], add_messages]
    audit_feedback: str
    user_profile: Dict[str, Any]
    glucose_history: List[Dict[str, Any]]
    pending_record: Dict[str, Any]
    record_decision: str
    is_safe: bool
    image_url: str
    vision_result: Dict[str, Any]
