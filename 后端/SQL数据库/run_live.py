"""同一项目库，两个仅本机可见的 HTTP 服务，采集器始终经 /api/ingest 提交。"""
import argparse
import os
import secrets
import sys
import threading
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from wsgiref.simple_server import make_server

import collector
from api_server import LocalThreadedServer, TrafficAPI
from traffic_db import DEFAULT_DB, TrafficDB

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "驱动程序" / "源代码与说明"))
from driver import App, Driver, ThreadedServer, watch


@contextmanager
def services():
    if not DEFAULT_DB.is_file():
        raise FileNotFoundError("缺少项目数据库，请先使用 SQLite 备份接口恢复原库")
    token = os.environ.get("TRAFFIC_WRITE_TOKEN", "").strip() or secrets.token_urlsafe(32)
    if not token.isascii() or not token.isprintable():
        raise ValueError("TRAFFIC_WRITE_TOKEN 必须使用可打印 ASCII 字符")
    os.environ["TRAFFIC_WRITE_TOKEN"] = token
    db = TrafficDB(DEFAULT_DB)
    with ExitStack() as stack:
        # 先绑定两个端口，端口已占用时不要误投至其他服务或启动重复采集。
        api = stack.enter_context(make_server("127.0.0.1", 8765, TrafficAPI(db, token),
                                              server_class=LocalThreadedServer))
        driver = Driver(ROOT, database=db.path)
        stack.callback(driver.close)
        print("预测模型", driver.registry["run_id"], driver.models, flush=True)
        web = stack.enter_context(make_server("127.0.0.1", 8780, App(driver),
                                              server_class=ThreadedServer))
        filename = datetime.now(timezone.utc).strftime("traffic-before-%Y%m%dT%H%M%S%fZ.sqlite3")
        backup = driver.backup(ROOT / "驱动程序" / "运行数据" / "备份" / filename)
        print("写入前备份", backup, flush=True)
        db.initialize()
        driver.initialize()
        stop = threading.Event()
        worker = threading.Thread(target=watch, args=(driver, stop), daemon=True)
        worker.start()
        stack.callback(worker.join, 30)
        stack.callback(stop.set)
        for server in (api, web):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
        print("采集接口 http://127.0.0.1:8765/api/ingest  驱动 http://127.0.0.1:8780/", flush=True)
        yield db


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="只采集一轮，保留服务供检查，按 Ctrl+C 退出")
    parser.add_argument("--resume",action="store_true",help="重启时沿用最近一次采集的五分钟周期")
    args = parser.parse_args()
    try:
        collector.check_config(args.once)
    except RuntimeError as error:
        parser.error(str(error))
    with services() as db:
        if args.resume and not args.once:
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(Path(db.path).as_uri()+'?mode=ro',uri=True)) as conn:
                latest=conn.execute('SELECT MAX(queried_at) FROM source_snapshots').fetchone()[0]
            if latest:
                age=(datetime.now(timezone.utc)-datetime.fromisoformat(latest)).total_seconds()
                if 0<=age<collector.INTERVAL:
                    print('已恢复服务，等待下一个采集周期。按 Ctrl+C 退出。',flush=True)
                    threading.Event().wait(collector.INTERVAL-age)
        result = collector.main(once=args.once)
        if args.once and result == 0:
            print("单次采集完成，预测监测继续运行，不再请求高德。按 Ctrl+C 退出。", flush=True)
            # Windows 下有超时的等待允许 Ctrl+C 触发服务清理。
            idle = threading.Event()
            while not idle.wait(1):
                pass
        return result


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("采集与本地服务已停止")
