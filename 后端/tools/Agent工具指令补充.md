# 方向工具提示

以项目根目录下 agent设置/traffic_agent_instruction.py 的运行时指令为准。字段、调用方法和边界见 [README](README.md)。路名及方向是查询单位，不向模型传入原始区段主键。挑选方向时保留原问题；当日降速比较调用 traffic_get_direction_trends，不逐段翻页。
