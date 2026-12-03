"""私人助理自测的环境变量读取，供 conftest 和各测试文件共用。"""

import os


def env(name, default=""):
    return os.environ.get(name, default).strip()


def repo(name, default):
    """本地仓库路径：环境变量优先，缺省用工作区下的默认目录。"""
    return env(name) or default
