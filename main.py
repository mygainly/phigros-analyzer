#!/usr/bin/env python3
"""Phigros 账号分析器入口。

用法：
    python main.py save.zip                 # 分析 Phigros 备份存档（zip）
    python main.py examples/demo_save.json  # 分析成绩 JSON
    python main.py --demo                   # 用示例账号预览
    python main.py --help
"""

import sys

from phigros_analyzer.cli import main

if __name__ == "__main__":
    sys.exit(main())
