# 路见 · 道路交通 Agent 启动与交接

## 从 Yang 分支启动

仓库根目录包含前端源码和成品、预测和采集程序、配置示例与测试。请向项目负责人单独获取 SQLite 备份和模型压缩包。个人密钥由每位使用者在本机填写。已有采集服务的电脑请先备份，避免用旧数据库覆盖新记录。

以下步骤适用于 Windows 上的新目录。后续命令均从项目根目录运行。

```powershell
git clone --branch Yang --single-branch https://github.com/wenjiabao1942/-agent.git TrafficAgent
Set-Location .\TrafficAgent
```

### 1. 恢复数据库和模型

1. 使用通过 SQLite 备份接口生成的一致性备份，复制到 `后端\SQL数据库\traffic.sqlite3`。先确认目标不存在。如果需要从正在采集的机器导出，可在该机器的项目根目录运行下面的命令，备份会放在项目目录外。
2. 将另行提供的 `交通预测模型-20261225T164453614501Z.zip` 解压到临时目录。压缩包内已有 `models` 文件夹。把里面的 `runs\20261225T164453614501Z` 整个目录复制到 `后端\交通预测程序\交通预测程序\models\runs\` 下，缺少 `runs` 时先创建。避免重复嵌套 `models\models`。
3. 仓库里的 `models\active.json` 指向同一版本。该版本目录应包含 `registry.json` 和 103 个 `.ubj` 文件。若要运行完整的发布一致性检查，还需要将同一版本目录复制到 `后端\模型运行日志\artifacts\runs\` 下。日常运行只需要预测程序目录中的一份。

在已有服务的电脑导出数据库时，以下命令只读取源库。请通过私下渠道交接导出的文件。

```powershell
.\驱动程序\.venv\Scripts\python.exe -c "import sqlite3, pathlib, uuid; source=pathlib.Path('后端/SQL数据库/traffic.sqlite3').resolve(); dst=source.parents[3]/('traffic-'+uuid.uuid4().hex+'.sqlite3'); a=sqlite3.connect(source.as_uri()+'?mode=ro',uri=True); b=sqlite3.connect(dst); a.backup(b); b.close(); a.close(); print(dst)"
```

### 2. 安装运行依赖

使用仓库自带的 `前端/dist` 即可，无需 Node.js。安装 64 位 Python 3.12，确保已加入 PATH。双击 `驱动程序\安装驱动依赖.cmd`，再运行以下命令。

```powershell
.\驱动程序\.venv\Scripts\python.exe -c "import xgboost; print(xgboost.__version__)"
```

如果提示缺少 `vcomp140.dll`，请检查 Windows 上的 Microsoft Visual C++ x64 运行库，再重新测试 XGBoost 导入。

### 3. 选择运行方式

| 目的 | 配置与启动 |
| --- | --- |
| 查看已入库的路况和预测 | 双击 `驱动程序\启动系统.cmd`。无需高德 Key。 |
| 单次采集调试 | 在 `后端\SQL数据库` 复制 `.env.example` 为 `.env.local`，填写一个高德 Web 服务 Key。在项目根目录运行 `.\驱动程序\启动实时采集.cmd --once`。 |
| 每 5 分钟自动采集并更新预测 | 填好三个不同的 `AMAP_KEY_1`、`AMAP_KEY_2`、`AMAP_KEY_3`，双击 `驱动程序\启动实时采集.cmd`。 |

运行时只选一个入口，保留终端窗口，按 Ctrl+C 停止。联合启动器会自动生成本次进程使用的 `TRAFFIC_WRITE_TOKEN`，通常可以留空。需要修改本地快照保存位置时，可设置 `TRAFFIC_OUTPUT_DIR`。详见[采集与数据库接口](后端/SQL数据库/README.md#实时采集启动)。

使用问答时，在 `agent设置` 文件夹内新建 `api key deepseek.txt`，以 UTF-8 保存个人 DeepSeek Key。未配置时仍可查看地图与预测。密钥、原始快照、日志、数据库、备份和模型权重均留在本机。

### 4. 检查实际运行状态

- 打开 [路见主页](http://127.0.0.1:8780/) 和 [网页服务状态](http://127.0.0.1:8780/api/health)。问答未配置时 `agent_ready` 为 `false`。
- 实时采集模式下检查 [数据库状态](http://127.0.0.1:8765/api/health)，对比两轮的快照数和观测数。
- 从 [道路列表](http://127.0.0.1:8780/api/roads) 选择有模型的区段，查看 `/api/roads/{id}?mode=live` 的 `observed_at` 和 `forecast`。满足模型输入窗口时会生成未来 5 至 30 分钟的六个预测点。自动模式可能显示历史窗口，核对实际采集时间后再判断实时性。

## 开发与验证

仅在修改网页源码或启动提示构建指纹不匹配时安装 Node.js，并重新构建网页。

```powershell
Push-Location .\前端
npm.cmd ci
npm.cmd run build
Pop-Location
```

第一条命令使用临时库，安装依赖后即可测试采集逻辑。第二条命令包含问答集成测试，需要先按第 1 节恢复数据库和预测权重。建议使用隔离的数据库副本。两组测试均不需要调用外部 API。

```powershell
.\驱动程序\.venv\Scripts\python.exe -B -m unittest discover -s .\后端\SQL数据库 -p test_collector.py
.\驱动程序\.venv\Scripts\python.exe -B -m unittest discover -s .\驱动程序\tests
```

如需在没有发布权重时重建本地模型，可在项目根目录运行以下命令。重建结果有独立版本号。驱动仅在默认发布版本缺少注册表且未指定其他模型路径时使用本地模型。

```powershell
Push-Location .\后端\模型运行日志
..\..\驱动程序\.venv\Scripts\python.exe -B -m traffic_predictor train --csv ..\..\traffic_training_data\traffic_observations.csv --artifacts ..\..\驱动程序\运行数据\models --threads 2
Pop-Location
```

修改问答时先查看 `agent设置/traffic_agent_instruction.py`，再检查 `驱动程序/源代码与说明/agent_service.py` 的输出规则和校验。保留结构化输出中的区段编号与证据字段，便于地图和曲线联动。
