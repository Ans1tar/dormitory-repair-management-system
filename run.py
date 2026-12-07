"""Local server entry point with debug mode off and an exclusive database lock."""

import argparse
from pathlib import Path

from waitress import serve

from app import create_app
from app.maintenance import database_lock

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="云园申")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument(
        "--database",
        type=Path,
        default=Path(__file__).resolve().parent / "instance/dormitory.sqlite3",
    )
    args = parser.parse_args()
    database = args.database.resolve()
    try:
        with database_lock(database):
            app = create_app({"DATABASE": database})
            print(f"云园申已启动：http://127.0.0.1:{args.port}", flush=True)
            serve(app, host="127.0.0.1", port=args.port, threads=4)
    except (RuntimeError, OSError) as error:
        parser.exit(1, f"启动失败：{error}\n")
