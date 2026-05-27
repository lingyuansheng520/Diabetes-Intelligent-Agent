import asyncio
import aiosqlite

from paths import DB_PATH


async def init_health_db():
    async with aiosqlite.connect(DB_PATH) as conn:
        # WeChat Mini Program multi-user tables.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS user_profiles (
                user_id TEXT PRIMARY KEY,
                name TEXT,
                age INTEGER,
                diabetes_type TEXT,
                target_min REAL DEFAULT 4.4,
                target_max REAL DEFAULT 7.0
            )
        """)
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS glucose_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                value REAL NOT NULL,
                category TEXT NOT NULL,
                log_time TIMESTAMP,
                notes TEXT
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS food_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                food_name TEXT,
                amount_text TEXT,
                weight_gram REAL,
                gl_value REAL,
                log_time TIMESTAMP
            )
        ''')
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS food_gi_table (
                food_name TEXT PRIMARY KEY,
                gi_value REAL,
                carb_100g REAL,
                category TEXT
            )
        ''')

        # --- 升级后的种子数据：增加了碳水含量数据 ---
        # 数据参考：中国食物成分表（近似值）
        initial_foods = [
            # 高GI系列 (>70)
            # 格式：(名称, GI值, 每100g碳水, 类别)
            ('白米饭', 83, 25.9, '主食'),
            ('白馒头', 88, 47.0, '主食'),
            ('西瓜', 72, 5.5, '水果'),
            ('法棍面包', 95, 51.0, '主食'),

            # 中GI系列 (55-70)
            ('全麦面包', 50, 41.0, '主食'),
            ('糙米', 68, 23.8, '主食'),
            ('香蕉', 60, 20.0, '水果'),
            ('菠萝', 66, 10.8, '水果'),

            # 低GI系列 (<55)
            ('燕麦', 55, 60.0, '主食'),
            ('苹果', 36, 12.3, '水果'),
            ('苦瓜', 24, 3.5, '蔬菜'),
            ('樱桃', 22, 9.9, '水果'),
            ('柚子', 25, 9.1, '水果'),
            ('西红柿', 15, 3.3, '蔬菜'),
            ('黄瓜', 15, 2.4, '蔬菜'),
            ('牛奶', 27, 4.8, '饮品')
        ]

        # 使用 4 个问号匹配 4 列数据
        await conn.executemany('INSERT OR REPLACE INTO food_gi_table VALUES (?, ?, ?, ?)', initial_foods)

        # 6. 初始化一个示例用户
        await conn.execute('''
        INSERT OR REPLACE INTO user_profiles (user_id, name, age, diabetes_type)
        VALUES ('user_001', '小明', 45, '2型')
        ''')
        await conn.execute('''
        INSERT OR REPLACE INTO user_profiles (user_id, name, age, diabetes_type, target_min, target_max)
        VALUES ('test_user_001', '测试用户', 45, '2型', 4.4, 7.0)
        ''')

        # 【新增】用药记录表
        # ======================
        await conn.execute('''
                   CREATE TABLE IF NOT EXISTS medication_logs
                   (
                       id        INTEGER PRIMARY KEY AUTOINCREMENT,
                       user_id   TEXT,
                       drug_name TEXT      NOT NULL, -- 用药种类：二甲双胍、胰岛素等
                       dosage    TEXT      NOT NULL, -- 用药剂量：如 500mg、10单位
                       take_time TIMESTAMP NOT NULL,-- 用药时间
                       notes     TEXT                -- 备注：如饭前/饭后/不良反应
                   )''')

        # Backward-compatible migration from the previous single-user demo tables.
        async def table_exists(table_name: str) -> bool:
            cursor = await conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table_name,),
            )
            return await cursor.fetchone() is not None

        if await table_exists("user_profile"):
            await conn.execute("""
                INSERT OR IGNORE INTO user_profiles (user_id, name, age, diabetes_type, target_min, target_max)
                SELECT user_id, name, age, diabetes_type, target_min, target_max
                FROM user_profile
            """)
        if await table_exists("blood_sugar_logs"):
            await conn.execute("""
                INSERT OR IGNORE INTO glucose_logs (id, user_id, value, category, log_time, notes)
                SELECT id, COALESCE(user_id, 'user_001'), value, category, log_time, notes
                FROM blood_sugar_logs
            """)
        if await table_exists("food_intake_logs"):
            await conn.execute("""
                INSERT OR IGNORE INTO food_logs (id, user_id, food_name, amount_text, weight_gram, gl_value, log_time)
                SELECT id, COALESCE(user_id, 'user_001'), food_name, amount_text, weight_gram, gl_value, log_time
                FROM food_intake_logs
            """)

        # 【新增】运动记录表
        # ======================
        await conn.execute('''
                   CREATE TABLE IF NOT EXISTS exercise_logs
                   (
                       id            INTEGER PRIMARY KEY AUTOINCREMENT,
                       user_id       TEXT,
                       exercise_type TEXT      NOT NULL, -- 运动类型：散步、慢跑、游泳、力量训练
                       duration_min  INTEGER   NOT NULL, -- 运动时长（分钟）
                       exercise_time TIMESTAMP NOT NULL,-- 运动时间
                       intensity     TEXT,               -- 强度：低/中/高
                       notes         TEXT                -- 备注
                   )''')
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_user_profiles_user_id ON user_profiles(user_id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_glucose_logs_user_id ON glucose_logs(user_id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_food_logs_user_id ON food_logs(user_id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_medication_logs_user_id ON medication_logs(user_id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_exercise_logs_user_id ON exercise_logs(user_id)")
        await conn.commit()
    print("✅ 糖尿病健康管理数据库初始化成功！")



if __name__ == "__main__":
    asyncio.run(init_health_db())