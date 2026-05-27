import os
from dotenv import load_dotenv
os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'
load_dotenv()
from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_chroma import Chroma
from langchain_huggingface import HuggingFaceEmbeddings # 使用新包名
from paths import BASE_DIR, VECTOR_DB_PATH
def init_drug_db():
    # 1. 加载文档 (如果没有PDF，改用 TextLoader 加载 .txt)
    # loader = PyPDFLoader("china_diabetes_2024.pdf")
    loader = TextLoader(str(BASE_DIR / "drug_knowledge.txt"), encoding='utf-8')
    documents = loader.load()

    # 2. 切分文档 (Chunking)
    # 为什么切分？因为大模型一次读不了一整本书，我们需要把它切成 500 字左右的小块
    text_splitter = RecursiveCharacterTextSplitter(
        separators=["\n\n", "\n", "。", "？", "！", " ", ""],
        chunk_size=350,
        chunk_overlap=70,
        add_start_index=True,  # 记住这个块在原文中的起始位置
    )
    texts = text_splitter.split_documents(documents)

    # 3. 向量化并存储 (Embedding & Vector Store)
    # 注意：这里为了方便演示使用了一个本地转换器，实际生产建议用 OpenAIEmbeddings
    embeddings = HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2")

    # 创建并保存数据库到本地目录 'vector_db'
    vector_db = Chroma.from_documents(
        documents=texts,
        embedding=embeddings,
        persist_directory=VECTOR_DB_PATH
    )
    print(f"✅ 权威知识库已成功转化为向量数据库，存储在 {VECTOR_DB_PATH}")


def init_run_db():
    loader=TextLoader(str(BASE_DIR / "run_knowledge.txt"), encoding='utf-8')
    documents=loader.load()
    text_splitter = RecursiveCharacterTextSplitter(separators=["#", "？", "！", " ", ""],
                                                   chunk_size=350,
                                                   chunk_overlap=70,
                                                   add_start_index=True)
    texts=text_splitter.split_documents(documents)
    embeddings = HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2")
    vector_db = Chroma.from_documents(
        documents=texts,
        embedding=embeddings,
        persist_directory=VECTOR_DB_PATH
    )
    print(f"✅ 权威知识库已成功转化为向量数据库，存储在 {VECTOR_DB_PATH}")
if __name__ == "__main__":
    init_drug_db()
    init_run_db()