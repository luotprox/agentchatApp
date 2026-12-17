#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容问题⑤：MariaDB/MySQL 跨发行版诊断与建库指引单测（纯 mock，不连真实数据库）。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))

import db_compat as db  # noqa: E402

PASSED = []


def check(name, cond):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        print(f"FAIL {name}")
        raise AssertionError(name)


def write_os_release(**kv):
    d = tempfile.mkdtemp(prefix="osrel_")
    p = os.path.join(d, "os-release")
    with open(p, "w", encoding="utf-8") as f:
        for k, v in kv.items():
            f.write(f'{k}="{v}"\n')
    return p


# ---------- 1. 发行版探测 ----------
p = write_os_release(ID="ubuntu", ID_LIKE="debian", VERSION_ID="24.04", PRETTY_NAME="Ubuntu 24.04")
info = db.detect_distro(p)
check("detect_distro 解析 ID", info["id"] == "ubuntu")
check("detect_distro 解析 ID_LIKE", info["id_like"] == "debian")
check("detect_distro 解析版本", info["version"] == "24.04")
check("debian 家族识别", db.distro_family(info) == "debian")

check("rhel 家族识别", db.distro_family({"id": "fedora", "id_like": "rhel fedora"}) == "rhel")
check("centos 家族识别", db.distro_family({"id": "centos", "id_like": "rhel"}) == "rhel")
check("arch 家族识别", db.distro_family({"id": "arch", "id_like": ""}) == "arch")
check("alpine 家族识别", db.distro_family({"id": "alpine", "id_like": ""}) == "alpine")
check("suse 家族识别", db.distro_family({"id": "opensuse-leap", "id_like": "suse opensuse"}) == "suse")
check("unknown 家族", db.distro_family({"id": "weird", "id_like": ""}) == "unknown")


# ---------- 2. socket 路径与服务名 ----------
check("debian 默认 socket", db.default_socket("debian", ["/run/mysqld/mysqld.sock"]) == "/run/mysqld/mysqld.sock")
check("rhel 优先 socket", db.default_socket("rhel", ["/var/lib/mysql/mysql.sock", "/run/mysqld/mysqld.sock"]) == "/var/lib/mysql/mysql.sock")
check("无现存 socket 时按家族给默认", db.default_socket("rhel", []) == "/var/lib/mysql/mysql.sock")
check("debian 服务名含 mariadb", "mariadb" in db.server_service_names("debian"))
check("rhel 服务名含 mysqld", "mysqld" in db.server_service_names("rhel"))


# ---------- 3. 建库 SQL 生成 ----------
sql = db.build_sql(family="debian", user="agentchat", password="agentchat", database="agentchat")
check("SQL 含 CREATE DATABASE", "CREATE DATABASE IF NOT EXISTS `agentchat`" in sql)
check("SQL 含 CREATE USER", "CREATE USER IF NOT EXISTS 'agentchat'@'localhost'" in sql)
check("SQL 含 GRANT", "GRANT ALL PRIVILEGES ON `agentchat`.*" in sql)
check("SQL 含 FLUSH", "FLUSH PRIVILEGES" in sql)
check("SQL 指定 native 插件", "mysql_native_password" in sql)

sql2 = db.build_sql(user="u'x", password="p'ass", database="d'base")
check("SQL 单引号转义(用户)", "u''x" in sql2)
check("SQL 单引号转义(密码)", "p''ass" in sql2)
check("SQL 单引号转义(库名)", "`d''base`" in sql2)


# ---------- 4. DSN 示例生成 ----------
ex = db.dsn_examples("debian", ["/run/mysqld/mysqld.sock"])
check("DSN 示例含 tcp", "MYSQL_HOST=localhost" in ex["tcp"])
check("DSN 示例含 socket", "MYSQL_SOCKET=/run/mysqld/mysqld.sock" in ex["unix"])
check("socket 示例含密码占位", "MYSQL_PASSWORD" in ex["unix"])


# ---------- 5. diagnose 结构化（注入 mock，不碰真实环境） ----------
class FakeRunResult:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def fake_run(cmd, **kw):
    if "--version" in cmd:
        return FakeRunResult(stdout="mysql  Ver 8.0.36\n")
    if "-e" in cmd:
        # unix_socket 场景
        return FakeRunResult(stdout="unix_socket\n")
    return FakeRunResult()


def fake_which(name):
    return "/usr/bin/mysql" if name in ("mysql", "mariadb") else None


class FakeSock:
    @staticmethod
    def create_connection(addr, timeout=None):
        return _Ctx()


class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


osr_rhel = write_os_release(ID="rhel", ID_LIKE="fedora", VERSION_ID="9")
env_rhel = {"MYSQL_USER": "root"}
r = db.diagnose(which=fake_which, run=fake_run, socket_module=FakeSock,
                os_release_path=osr_rhel, environ=env_rhel)
check("diagnose 识别 rhel 家族", r["family"] == "rhel")
check("diagnose 报出 unix_socket 插件", r["auth_plugin"] == "unix_socket")
check("diagnose 生成 socket 建议", any("MYSQL_SOCKET" in a for a in r["advice"]))
check("diagnose 结论提示 unix_socket", "unix_socket" in r["conclusion"])
check("diagnose checks 非空", len(r["checks"]) >= 6)

# 无客户端 + 无 socket + TCP 不通 → 顶层结论应提示装服务
osr_ubuntu = write_os_release(ID="ubuntu", ID_LIKE="debian")
class NoSock:
    @staticmethod
    def create_connection(addr, timeout=None):
        raise OSError("refused")

r2 = db.diagnose(which=lambda n: None, run=lambda c, **k: FakeRunResult(),
                 socket_module=NoSock, os_release_path=osr_ubuntu, environ={},
                 path_exists=lambda p: False)
check("无数据库时结论提示先装服务", "未检测到可达" in r2["conclusion"])
check("无客户端时给出安装建议", any("客户端" in a for a in r2["advice"]))

# 权限不足查询插件：不应被当成问题
def denied_run(cmd, **kw):
    if "--version" in cmd:
        return FakeRunResult(stdout="mariadb 10.11\n")
    if "-e" in cmd:
        return FakeRunResult(stderr="ERROR 1142 (42000): SELECT command denied", returncode=1)
    return FakeRunResult()

r3 = db.diagnose(which=fake_which, run=denied_run, socket_module=FakeSock,
                 os_release_path=osr_ubuntu, environ={}, path_exists=lambda p: True)
plugin_check = [c for c in r3["checks"] if "认证插件" in c[0]][0]
check("权限不足查询插件被视为中性", plugin_check[1] is True and "无权查询" in plugin_check[2])


# ---------- 6. 脚本接入静态检查 ----------
script = open(os.path.join(ROOT, "scripts", "agentchat"), encoding="utf-8").read()
check("脚本定义 DB_COMPAT", "DB_COMPAT=" in script)
check("脚本含 cmd_db", "cmd_db()" in script)
check("主分发含 db)", "    db)" in script)
check("help 含 db diagnose", "db diagnose|init" in script)

print(f"\n数据库兼容(⑤)：{len(PASSED)} 项通过")
