import os
try:
    from dotenv import load_dotenv
except ModuleNotFoundError:
    def load_dotenv():
        return False
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage

from constants import SYSTEM_PROMPT_DIABETES
# 统一从 state.py 引入；State 保留为向后兼容别名
from state import AgentState
from paths import BASE_DIR
State = AgentState

load_dotenv(BASE_DIR / ".env")
api_key = os.getenv("DEEPSEEK_API_KEY")
base_url = os.getenv("DEEPSEEK_API_URL")
api_key1 = os.getenv('DOUBAO_API_KEY')
base_url1 = os.getenv('DOUBAO_API_URL')


# 2. 初始化 LLM
llm = ChatOpenAI(
    model="deepseek-chat",
    api_key=api_key,
    base_url=base_url,
    temperature=0.0,
)

client = ChatOpenAI(
    base_url=base_url1,
    api_key=api_key1,
    model="doubao-seed-1-6-vision-250815",
    temperature=0.0,
)


# 3. 全局 SystemMessage —— 12 条铁律
# 任何调用主 LLM 的节点（call_model / rewrite_node / knowledge_learning_workflow）
# 都应当通过 [SYSTEM_MESSAGE, ...] 的方式注入，确保角色与规则一致。
SYSTEM_MESSAGE = SystemMessage(content=SYSTEM_PROMPT_DIABETES)
