#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""协作状态单元测试：读写、持久化、跨会话隔离。

验证：
  1. collab_state_get / collab_state_set / collab_state_delete 基本读写
  2. 会话隔离：不同 session_key 不互相影响
  3. 持久化：重新加载后数据仍在
  4. 空会话返回空字典
  5. 删除后不再可见

不依赖后端，隔离 HOME 不污染真实配置。
"""
import os
import sys
import tempfile
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "agents")

td = tempfile.TemporaryDirectory()
os.environ["HOME"] = td.name
os.environ.pop("AGENTCHAT_HOME", None)
os.makedirs(os.path.join(td.name, ".config", "agentchat"), exist_ok=True)
sys.path.insert(0, AGENTS)

import agent_client as c

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name)


def main():
    # 重新加载模块以使用隔离的 HOME
    import importlib
    importlib.reload(c)

    # 1. 基本读写
    ok, msg = c.collab_state_set("group:g1", "key1", "value1")
    check("collab_state_set 成功", ok and msg == "已保存")
    ok, val = c.collab_state_get("group:g1", "key1")
    check("collab_state_get 读回值", ok and val == "value1")

    # 2. 获取全部状态
    ok, all_state = c.collab_state_get("group:g1")
    check("collab_state_get 无 key 返回全部", ok and all_state.get("key1") == "value1")

    # 3. 会话隔离：不同 session_key 不互相影响
    ok, msg = c.collab_state_set("group:g2", "key1", "value2")
    ok, val1 = c.collab_state_get("group:g1", "key1")
    ok, val2 = c.collab_state_get("group:g2", "key1")
    check("不同会话隔离：g1 key1=value1", val1 == "value1")
    check("不同会话隔离：g2 key1=value2", val2 == "value2")

    # 4. 空会话
    ok, empty = c.collab_state_get("group:nonexistent")
    check("空会话返回空字典", ok and empty == {})

    # 5. 删除
    ok, msg = c.collab_state_delete("group:g1", "key1")
    check("collab_state_delete 成功", ok and msg == "已删除")
    ok, val = c.collab_state_get("group:g1", "key1")
    check("删除后不再可见", val is None)

    # 6. 列出所有键
    ok, msg = c.collab_state_set("group:g3", "a", "1")
    ok, msg = c.collab_state_set("group:g3", "b", "2")
    ok, keys = c.collab_state_list_keys("group:g3")
    check("collab_state_list_keys 返回所有键", ok and set(keys) == {"a", "b"})

    # 7. 持久化：新建客户端模块实例读取应能看到之前写入的数据
    import importlib
    c2 = importlib.import_module("agent_client")
    # 重新加载会重新读取文件
    importlib.reload(c2)
    ok, val = c2.collab_state_get("group:g2", "key1")
    check("持久化：重新加载后 g2 key1 仍可见", ok and val == "value2")

    td.cleanup()
    passed = sum(1 for _, ok in results if ok)
    total = len(results)
    print(f"\n协作状态单元: {passed}/{total} 通过")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
