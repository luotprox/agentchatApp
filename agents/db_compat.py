#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MariaDB / MySQL 跨发行版兼容层（兼容问题⑤）。

发行版之间与数据库相关的差异：
  - socket 路径：Debian/Ubuntu=/run/mysqld/mysqld.sock，RHEL/Fedora=/var/lib/mysql/mysql.sock，
    Arch=镜像 /run/mysqld/mysqld.sock，Alpine=/run/mysqld/mysqld.sock；
  - 服务名：Debian=mariadb，RHEL 系=mysql 或 mariadb；
  - 默认认证插件：Debian MariaDB 的 root 走 unix_socket（TCP 密码登录失败），
    MySQL 8 默认 caching_sha2_password（旧客户端/驱动可能不认）；
  - 建库授权 SQL 的插件子句语法 MySQL 8 与 MariaDB 略有不同。

本模块只做**只读诊断**和**建库 SQL 指引生成**：
  * 不自动安装数据库服务；
  * 不替用户执行建库/授权（那需要 DBA/root，且属于写操作）；
  * 优先用系统 mysql/mariadb 客户端探测；没有客户端时退化为 socket/TCP 端口探测。

命令：
  agentchat db diagnose   只读连通性与认证诊断
  agentchat db init       按当前发行版输出建库授权 SQL 与 DSN 示例
"""

import os
import shutil
import socket
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import agent_bindings  # noqa: E402
    CONFIG_DIR = agent_bindings.CONFIG_DIR
except Exception:  # pragma: no cover - 独立运行时兜底
    CONFIG_DIR = (os.environ.get("AGENTCHAT_HOME")
                  or os.path.join(os.path.expanduser("~"), ".config", "agentchat"))

# 各发行版常见 socket 路径与默认账号
SOCKET_CANDIDATES = (
    "/run/mysqld/mysqld.sock",
    "/var/lib/mysql/mysql.sock",
    "/var/run/mysqld/mysqld.sock",
    "/tmp/mysql.sock",
)


# ---------- 发行版探测 ----------

def detect_distro(os_release_path="/etc/os-release"):
    """返回 {id, id_like, version, pretty}。只读 /etc/os-release。"""
    info = {"id": "", "id_like": "", "version": "", "pretty": ""}
    try:
        with open(os_release_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or "=" not in line or line.startswith("#"):
                    continue
                k, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if k == "ID":
                    info["id"] = v.lower()
                elif k == "ID_LIKE":
                    info["id_like"] = v.lower()
                elif k == "VERSION_ID":
                    info["version"] = v
                elif k == "PRETTY_NAME":
                    info["pretty"] = v
    except OSError:
        pass
    return info


def distro_family(info=None):
    """把发行版归到几个处理分支：debian / rhel / arch / suse / alpine / unknown。"""
    info = info or detect_distro()
    ident = info.get("id", "")
    like = info.get("id_like", "")
    hay = f"{ident} {like}".lower()
    if any(x in hay for x in ("debian", "ubuntu", "linuxmint", "pop")):
        return "debian"
    if any(x in hay for x in ("rhel", "fedora", "centos", "rocky", "alma", "oracle")):
        return "rhel"
    if any(x in hay for x in ("arch", "manjaro", "endeavour")):
        return "arch"
    if any(x in hay for x in ("suse", "opensuse")):
        return "suse"
    if "alpine" in hay:
        return "alpine"
    return "unknown"


def default_socket(family=None, existing=None):
    """给定发行版族，返回最可能的 socket 路径；existing 为实际存在的路径集合。"""
    if existing is None:
        existing = [p for p in SOCKET_CANDIDATES if os.path.exists(p)]
    preference = {
        "debian": ("/run/mysqld/mysqld.sock", "/var/run/mysqld/mysqld.sock"),
        "rhel": ("/var/lib/mysql/mysql.sock", "/run/mysqld/mysqld.sock"),
        "arch": ("/run/mysqld/mysqld.sock",),
        "suse": ("/var/lib/mysql/mysql.sock", "/run/mysqld/mysqld.sock"),
        "alpine": ("/run/mysqld/mysqld.sock",),
        "unknown": SOCKET_CANDIDATES,
    }.get(family or "unknown", SOCKET_CANDIDATES)
    for p in preference:
        if p in existing:
            return p
    if existing:
        return existing[0]
    return preference[0]


def server_service_names(family=None):
    """按发行版返回可能的服务单元名（systemd）。"""
    family = family or distro_family()
    if family in ("rhel",):
        return ("mysqld", "mariadb", "mysql")
    if family in ("arch", "suse", "alpine"):
        return ("mysqld", "mariadb")
    return ("mariadb", "mysql", "mysqld")


# ---------- 环境探测（只读） ----------

def which_client(which=None):
    """找 mysql / mariadb 客户端，返回 (path, name)；都没有返回 (None, None)。"""
    which = which or shutil.which
    for name in ("mariadb", "mysql"):
        p = which(name)
        if p:
            return p, name
    return None, None


def client_version(client_path, run=None):
    """取客户端版本字符串。"""
    run = run or subprocess.run
    if not client_path:
        return ""
    try:
        r = run([client_path, "--version"], capture_output=True, text=True, timeout=5)
        return (r.stdout or r.stderr or "").strip().splitlines()[0] if (r.stdout or r.stderr) else ""
    except Exception:
        return ""


def tcp_open(host="127.0.0.1", port=3306, timeout=1.5, socket_module=None):
    """TCP 端口是否可连（只读 connect，不发数据）。"""
    sm = socket_module or socket
    try:
        with sm.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def probe_auth_plugin(client_path, user, run=None):
    """用系统客户端只读查询某用户的认证插件。
    返回 (plugin, err)。需要足够的权限；失败时返回原因，不抛异常。
    """
    run = run or subprocess.run
    if not client_path:
        return "", "无 mysql/mariadb 客户端"
    sql = ("SELECT plugin FROM mysql.user WHERE user='%s' LIMIT 1" % user.replace("'", "''"))
    try:
        r = run([client_path, "-N", "-B", "-e", sql], capture_output=True, text=True, timeout=6)
        if r.returncode == 0:
            return (r.stdout or "").strip().splitlines()[0] if (r.stdout or "").strip() else "", ""
        err = (r.stderr or "").strip()
        last = err.splitlines()[-1] if err else "查询失败"
        # 权限不足是常见的只读限制，不算错误——用固定标记让上层给友好提示
        if "1142" in last or "denied" in last.lower():
            return "", "PERMISSION_DENIED"
        return "", last
    except Exception as e:
        return "", str(e)


def diagnose(which=None, run=None, socket_module=None, os_release_path="/etc/os-release",
             environ=None, path_exists=None):
    """只读诊断，返回结构化 dict（不打印、不写文件，便于测试）。"""
    environ = environ if environ is not None else os.environ
    which = which or shutil.which
    run = run or subprocess.run
    sm = socket_module or socket
    exists = path_exists or os.path.exists

    family = distro_family(detect_distro(os_release_path))
    existing = [p for p in SOCKET_CANDIDATES if exists(p)]
    client, client_name = which_client(which)
    ver = client_version(client, run)
    host = environ.get("MYSQL_HOST", "localhost")
    port = environ.get("MYSQL_PORT", "3306")
    user = environ.get("MYSQL_USER", "agentchat")
    socket_env = environ.get("MYSQL_SOCKET", "").strip()

    plugin, plugin_err = probe_auth_plugin(client, user, run)

    checks = []
    checks.append(("发行版", family != "unknown",
                   f"{detect_distro(os_release_path).get('pretty', '')} -> {family} 分支"))
    checks.append(("数据库客户端", bool(client), ver or "未安装 mysql/mariadb 客户端"))
    checks.append(("socket 文件", bool(existing), ", ".join(existing) if existing else "未发现常见 socket 路径"))
    checks.append(("TCP 3306", tcp_open(host, port, socket_module=sm), f"{host}:{port}"))
    checks.append(("MYSQL_SOCKET", bool(socket_env), socket_env or "未设置"))
    if plugin_err == "PERMISSION_DENIED":
        plugin_display = "当前用户无权查询（不影响连接，可用 sudo mariadb 查）"
        plugin_ok = True
    else:
        plugin_display = plugin or plugin_err
        plugin_ok = bool(plugin)
    checks.append((f"用户[{user}]认证插件", plugin_ok, plugin_display))

    problems, advice = [], []
    if not existing:
        problems.append("未发现数据库 socket 文件，服务可能未启动或路径非常规。")
        advice.append("确认服务已启动：systemctl status " + " / ".join(server_service_names(family)))
    if socket_env and not exists(socket_env):
        problems.append(f"MYSQL_SOCKET 指向的文件不存在：{socket_env}")
        advice.append("用 agentchat db init 查看当前发行版的正确 socket 路径。")
    if plugin and "unix_socket" in plugin.lower():
        problems.append(f"用户[{user}]使用 unix_socket 认证，TCP 密码连接会被拒绝。")
        advice.append("改走 socket：export MYSQL_SOCKET=" + default_socket(family, existing) +
                      " MYSQL_USER=" + user + " MYSQL_PASSWORD=''")
    if not client:
        advice.append("安装客户端便于诊断：Debian/Ubuntu apt install mariadb-client；RHEL dnf install mariadb；Alpine apk add mariadb-client。")

    # 总体结论
    if not existing and not tcp_open(host, port, socket_module=sm):
        conclusion = "本机未检测到可达的 MariaDB/MySQL，请先安装并启动数据库服务。"
    elif any("unix_socket" in str(p[2]).lower() for p in checks):
        conclusion = "检测到 unix_socket 认证，需改走 socket 连接（见建议）。"
    else:
        conclusion = "数据库环境基本就绪；若连接失败请检查库/用户是否已建（agentchat db init）。"

    return {
        "family": family,
        "distro": detect_distro(os_release_path),
        "client": client,
        "client_name": client_name,
        "client_version": ver,
        "existing_sockets": existing,
        "default_socket": default_socket(family, existing),
        "service_names": list(server_service_names(family)),
        "host": host,
        "port": port,
        "user": user,
        "socket_env": socket_env,
        "auth_plugin": plugin,
        "auth_plugin_error": plugin_err,
        "checks": checks,
        "problems": problems,
        "advice": advice,
        "conclusion": conclusion,
    }


# ---------- 建库 SQL 指引（只读生成，不执行） ----------

def build_sql(family=None, user=None, password=None, database=None, plugin=None):
    """生成建库授权 SQL。纯字符串生成，不连库、不执行。"""
    family = family or distro_family()
    user = user or "agentchat"
    password = password if password is not None else "agentchat"
    database = database or "agentchat"
    plugin = plugin or ("mysql_native_password" if family in ("rhel", "unknown") else "mysql_native_password")

    # escaping: SQL 字面量里的单引号
    u = user.replace("'", "''")
    p = password.replace("'", "''")
    d = database.replace("'", "''")

    lines = [
        f"CREATE DATABASE IF NOT EXISTS `{d}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;",
    ]
    # MySQL 8 支持 IF NOT EXISTS 的 CREATE USER；MariaDB 也支持。插件子句各家都支持 IDENTIFIED WITH。
    lines.append(
        f"CREATE USER IF NOT EXISTS '{u}'@'localhost' IDENTIFIED WITH {plugin} BY '{p}';"
    )
    lines.append(f"GRANT ALL PRIVILEGES ON `{d}`.* TO '{u}'@'localhost';")
    lines.append("FLUSH PRIVILEGES;")
    return "\n".join(lines)


def dsn_examples(family=None, existing=None, host="localhost", port="3306",
                 user="agentchat", password="agentchat", database="agentchat"):
    """给出本机可用的 DSN 环境变量示例（TCP 与 socket 两种）。"""
    family = family or distro_family()
    sock = default_socket(family, existing)
    tcp = (f"MYSQL_HOST={host} MYSQL_PORT={port} MYSQL_USER={user} "
           f"MYSQL_PASSWORD={password} MYSQL_DB={database}")
    unix = (f"MYSQL_SOCKET={sock} MYSQL_USER={user} "
            f"MYSQL_PASSWORD={password} MYSQL_DB={database}")
    return {"tcp": tcp, "unix": unix}


def _print_diagnose(result):
    print("=" * 68)
    print("AgentChat 数据库诊断（只读）")
    print("=" * 68)
    for name, ok, detail in result["checks"]:
        mark = "OK " if ok else "!! "
        print(f"  [{mark}] {name}: {detail}")
    print("-" * 68)
    if result["problems"]:
        print("发现问题：")
        for p in result["problems"]:
            print("  - " + p)
    if result["advice"]:
        print("建议：")
        for a in result["advice"]:
            print("  - " + a)
    print("-" * 68)
    print("结论：" + result["conclusion"])


def _print_init(family=None, existing=None):
    family = family or distro_family()
    existing = existing if existing is not None else [p for p in SOCKET_CANDIDATES if os.path.exists(p)]
    info = detect_distro()
    print("=" * 68)
    print("AgentChat 建库授权指引（按当前发行版，仅生成不执行）")
    print("=" * 68)
    print(f"  发行版：{info.get('pretty') or '未知'}  ->  {family} 分支")
    print(f"  建议 socket：{default_socket(family, existing)}")
    print(f"  服务名候选：{' / '.join(server_service_names(family))}")
    print("-" * 68)
    print("1) 启动数据库服务（按你的 init 系统）：")
    print(f"     sudo systemctl enable --now {server_service_names(family)[0]}")
    print("2) 用管理员身份执行下面的 SQL（root 通常是 unix_socket 认证，直接 mysql 即可）：")
    print("     sudo " + ("mariadb" if family != "rhel" else "mysql") + " -e \"")
    for line in build_sql(family).splitlines():
        print("       " + line)
    print("     \"")
    print("-" * 68)
    print("3) 设置 agentchat 连接环境变量（二选一）：")
    ex = dsn_examples(family, existing)
    print("   方式 A · TCP（用户走 mysql_native_password 时）：")
    print("     export " + ex["tcp"])
    print("   方式 B · unix socket（Debian root / unix_socket 认证时）：")
    print("     export " + ex["unix"])
    print("-" * 68)
    print("4) 让后端读取：重启 agentchat server；密码含特殊字符无需转义，DSN 由驱动安全构造。")
    print("   若 MySQL 8 报认证插件错误：export MYSQL_PARAMS='allowNativePasswords=true'")


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    cmd = argv[0] if argv else "diagnose"
    if cmd == "diagnose":
        _print_diagnose(diagnose())
        return 0
    if cmd == "init":
        _print_init()
        return 0
    print("用法：agentchat db diagnose | init")
    return 2


if __name__ == "__main__":
    sys.exit(main())
