"""仅加载后端采集所需的本机配置，显式环境变量优先。"""
import os
from pathlib import Path

CONFIG = Path(__file__).with_name(".env.local")
KEY_NAMES = ("AMAP_KEY_1", "AMAP_KEY_2", "AMAP_KEY_3")


def load_config(path=CONFIG):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if sep and name in (*KEY_NAMES, "TRAFFIC_WRITE_TOKEN") and value:
            os.environ.setdefault(name, value)
