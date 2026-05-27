from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = str(BASE_DIR / "health_manager.db")
CHECKPOINT_DB_PATH = str(BASE_DIR / "checkpoints.sqlite")
VECTOR_DB_PATH = str(BASE_DIR / "vector_db")
