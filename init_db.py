"""初始化本地数据库：在 data/ 下创建一个干净的空库（表结构由 db.SCHEMA 自动创建）。

用法：
    python init_db.py            # 没有库则创建；已有库则只补齐缺失的表（不清数据）
    python init_db.py --reset    # 删除并重建（会清空本地数据，慎用）
"""
import os
import sqlite3
import sys

import db


def main():
    if "--reset" in sys.argv[1:]:
        removed = False
        for suffix in ("", "-wal", "-shm"):
            path = db.DB_PATH + suffix
            if os.path.exists(path):
                os.remove(path)
                removed = True
        print("已删除旧数据库" if removed else "没有找到旧数据库，直接新建")

    db.init_db()
    conn = sqlite3.connect(db.DB_PATH)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
    finally:
        conn.close()

    print(f"数据库就绪：{db.DB_PATH}")
    print(f"共 {len(tables)} 张表：{', '.join(tables)}")
    print("提示：直接运行 app.py 也会自动建库建表；本脚本用于手动初始化或重置。")


if __name__ == "__main__":
    main()
