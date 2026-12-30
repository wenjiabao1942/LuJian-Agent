import argparse
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import requests

from collector_config import load_config


API_URL = "https://restapi.amap.com/v3/traffic/status/rectangle"
INGEST_URL = "http://127.0.0.1:8765/api/ingest"

# 数据保存根目录
OUTPUT_DIR = Path(os.environ.get("TRAFFIC_OUTPUT_DIR", r"C:\trafficFlow\Data"))

# 每轮采集间隔：5 分钟
INTERVAL = 300

# 切换到下一个 Key 前稍等，避免短时间内连续请求
KEY_SWITCH_DELAY = 2

# 中国标准时间 UTC+8，避免服务器时区设置错误
CHINA_TIMEZONE = timezone(timedelta(hours=8))

# 上海交通大学闵行校区及其周边
REGION_NAME = "sjtu_minhang"
RECTANGLE = "121.415,31.010;121.465,31.050"

# 与旧脚本的直写队列隔离，避免两个程序竞争同一待提交文件。
PENDING_DIR_NAME = ".pending-agent"

local_api = requests.Session()
local_api.trust_env = False  # 本机 Bearer 令牌不走代理或 netrc。
session = requests.Session()
session.headers.update(
    {
        "User-Agent": "SJTU-Traffic-Collector/1.0",
    }
)


def load_keys():
    candidates = [os.environ.get(f"AMAP_KEY_{index}") for index in range(1, 4)]

    keys = []
    seen = set()

    for key in candidates:
        if not key:
            continue

        key = key.strip()

        if key and key not in seen:
            keys.append(key)
            seen.add(key)

    if not keys:
        raise RuntimeError(
            "请在 .env.local 或环境变量中配置 AMAP_KEY_1。"
        )

    return keys


def check_config(once):
    load_config()
    keys = load_keys()
    if not once and len(keys) < 3:
        raise RuntimeError("全天模式需要三个不同的高德 Key，请填写后端/SQL数据库/.env.local。单次联调可用 --once")


def request_with_key_failover(rectangle):
    """
    按顺序尝试所有 Key。

    一个 Key 成功后立即返回，不再调用后面的 Key。
    只有网络错误、HTTP 错误、JSON 错误或高德返回失败时，
    才会尝试下一个 Key。
    """
    keys = load_keys()
    failures = []

    params_without_key = {
        "rectangle": rectangle,
        "level": 5,
        "extensions": "all",
        "output": "JSON",
    }

    for key_index, key in enumerate(keys, start=1):
        if key_index > 1:
            time.sleep(KEY_SWITCH_DELAY)

        params = {
            **params_without_key,
            "key": key,
        }

        try:
            logging.info("正在使用 Key %s 请求", key_index)

            response = session.get(
                API_URL,
                params=params,
                timeout=(10, 30),
                allow_redirects=False,
            )
            response.raise_for_status()

            data = response.json()

        except requests.RequestException as exc:
            reason = f"网络或 HTTP 错误：{type(exc).__name__}"
            if exc.response is not None:
                reason += f" HTTP {exc.response.status_code}"
            failures.append(f"Key {key_index}: {reason}")

            logging.warning(
                "Key %s 请求失败：%s",
                key_index,
                reason,
            )
            continue

        except ValueError:
            reason = "返回内容不是有效 JSON"
            failures.append(f"Key {key_index}: {reason}")

            logging.warning(
                "Key %s 返回格式错误：%s",
                key_index,
                reason,
            )
            continue

        if not isinstance(data, dict):
            failures.append(f"Key {key_index}: 响应不是 JSON 对象")
            continue
        status = str(data.get("status", ""))
        infocode = str(data.get("infocode", ""))
        info = str(data.get("info", "")).replace(key, "[已隐藏]")

        if status == "1" and infocode == "10000":
            logging.info(
                "Key %s 请求成功：status=%s info=%s",
                key_index,
                status,
                info,
            )
            return data, key_index

        reason = (
            f"高德接口失败：status={status}, "
            f"info={info}, infocode={infocode}"
        )
        failures.append(f"Key {key_index}: {reason}")

        logging.warning(
            "Key %s 无法返回有效数据："
            "status=%s info=%s infocode=%s",
            key_index,
            status,
            info,
            infocode,
        )

    failure_text = "；".join(failures)

    raise RuntimeError(
        f"所有高德 Key 均请求失败：{failure_text}"
    )


def save_snapshot_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def submit_snapshot(snapshot: dict) -> dict:
    # 保持原始字段和插入顺序，让后端生成与旧版直写完全一致的内容哈希。
    token = os.environ.get("TRAFFIC_WRITE_TOKEN", "").strip()
    if not token:
        raise RuntimeError("未配置 TRAFFIC_WRITE_TOKEN")
    response = local_api.post(
        INGEST_URL,
        json={"snapshot": snapshot},
        headers={"Authorization": f"Bearer {token}"},
        timeout=(3, 30),
        allow_redirects=False,
    )
    if response.status_code != 200:
        raise requests.HTTPError(f"入库接口 HTTP {response.status_code}", response=response)
    result = response.json()
    if isinstance(result, dict):
        if result.get("status") == "skipped" and result.get("reason") == "already_imported":
            return result
        if (result.get("status") == "imported" and result.get("api_status") == "1"
                and isinstance(result.get("snapshot_id"), int)
                and result.get("roads") == len(snapshot["response"]["trafficinfo"].get("roads", []))):
            return result
    raise ValueError("入库回执不完整或与原快照不符")


def write_pending_snapshots(deadline: float) -> bool:
    pending_dir = OUTPUT_DIR / PENDING_DIR_NAME
    pending_files = sorted(pending_dir.glob(f"*_{REGION_NAME}.*.json"), reverse=True)

    # 优先写入最新路况。到下一轮采集时间时，剩余文件留待补写。
    for pending in pending_files:
        try:
            content = pending.read_text(encoding="utf-8")
        except FileNotFoundError:
            # 另一个进程已经提交并清理了这份快照。
            continue
        except OSError:
            logging.exception("读取待入库文件失败，文件=%s", pending)
            continue

        try:
            stem, _, _ = pending.name.rsplit(".", 2)
            archive = OUTPUT_DIR / f"data-{stem[:8]}" / f"{stem}.json"
            if not archive.is_file():
                # 采集可能在保存待入库文件后、发布归档文件前中断。
                save_snapshot_file(archive, content)
            result = submit_snapshot(json.loads(content))
            pending.unlink(missing_ok=True)
            if result["status"] == "imported":
                logging.info(
                    "数据库写入成功，文件=%s，快照=%s，观测数=%s",
                    archive.name, result["snapshot_id"], result["roads"],
                )
            else:
                logging.info("快照已入库，跳过重复写入，文件=%s", archive.name)
        except requests.RequestException as exc:
            code = exc.response.status_code if exc.response is not None else None
            logging.error("入库失败 %s HTTP=%s，保留待补写文件 %s", type(exc).__name__, code, pending)
            if code not in (400, 409):
                break
        except (OSError, ValueError):
            logging.exception("快照处理失败，保留待入库文件=%s", pending)

        if time.monotonic() >= deadline:
            break
    return not any(pending_dir.glob(f"*_{REGION_NAME}.*.json"))


def collect_once():
    now = datetime.now(CHINA_TIMEZONE)

    day_dir = OUTPUT_DIR / now.strftime("data-%Y%m%d")

    stamp = now.strftime("%Y%m%d_%H%M%S")

    logging.info(
        "开始采集区域 %s，矩形=%s",
        REGION_NAME,
        RECTANGLE,
    )

    data, key_index = request_with_key_failover(RECTANGLE)
    traffic = data.get("trafficinfo")
    if not isinstance(traffic, dict) or not isinstance(traffic.get("roads", []), list):
        raise ValueError("高德响应没有有效的 trafficinfo 或 roads")

    output = {
        "query_time": now.isoformat(),
        "region": REGION_NAME,
        "rectangle": RECTANGLE,
        # 只记录使用的是第几个 Key，不保存 Key 内容
        "key_index": key_index,
        "response": data,
    }

    target = day_dir / f"{stamp}_{REGION_NAME}.json"
    pending = OUTPUT_DIR / PENDING_DIR_NAME / f"{target.stem}.{uuid4().hex}.json"
    content = json.dumps(output, ensure_ascii=False, indent=2)

    # 先持久化待入库副本，再按原文件名保存供后续使用的 JSON。
    save_snapshot_file(pending, content)
    save_snapshot_file(target, content)

    evaluation = traffic.get("evaluation")
    if not isinstance(evaluation, dict):
        evaluation = {}
    if not traffic.get("roads"):
        logging.warning("本批没有道路，仅保存真实快照，不生成观测")

    logging.info(
        "采集成功，文件=%s，畅通=%s，缓行=%s，"
        "拥堵=%s，未知=%s，综合评价=%s",
        target,
        evaluation.get("expedite"),
        evaluation.get("congested"),
        evaluation.get("blocked"),
        evaluation.get("unknown"),
        evaluation.get("description"),
    )


def main(once=False):
    if not os.environ.get("TRAFFIC_WRITE_TOKEN", "").strip():
        raise RuntimeError("缺少 TRAFFIC_WRITE_TOKEN，请使用联合启动脚本")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(OUTPUT_DIR / "collector.log", encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )
    logging.info("高德交通态势采集程序启动")
    logging.info("采集间隔：%s 秒", INTERVAL)
    logging.info("数据目录：%s", OUTPUT_DIR)
    logging.info("入库接口：%s", INGEST_URL)

    while True:
        started = time.monotonic()
        collected = False
        try:
            collect_once()
            collected = True

        except Exception:
            # 三个 Key 均失败或发生其他异常时，
            # 记录日志并等待下一轮，不退出程序。
            logging.exception("本轮采集失败")

        flushed = write_pending_snapshots(deadline=started + INTERVAL)
        if once:
            return 0 if collected and flushed else 1

        elapsed = time.monotonic() - started
        sleep_seconds = max(1, INTERVAL - elapsed)

        logging.info(
            "本轮结束，%.1f 秒后开始下一轮",
            sleep_seconds,
        )

        time.sleep(sleep_seconds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="只采集并提交一轮")
    try:
        args = parser.parse_args()
        check_config(args.once)
        raise SystemExit(main(once=args.once))
    except RuntimeError as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        logging.info("程序被手动停止")
