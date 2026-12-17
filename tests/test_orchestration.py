"""端到端模拟：用户让 opencode 指挥 -> opencode @ workers -> worker 回报 opencode。
验证三步：清洗不吞 @、回报不被防环挡、链超过第一跳。"""
import os, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
td = tempfile.TemporaryDirectory()
os.environ["HOME"] = td.name
os.environ.pop("AGENTCHAT_HOME", None)
sys.path.insert(0, os.path.join(ROOT, "agents"))

import agent_bindings as ab
import reply_sanitize as rs
import agent_client as c

# ---- 1. opencode 的"指挥"回复：含链式关键词 + 多个 @ ----
opencode_reply = (
    "根据链式调度规则，我先定主题为太空射击。\n"
    "链式调度继续，@grok 请实现核心逻辑，@hermes 请做美术资源，完成后回报给我。"
)
body = rs.sanitize_reply(opencode_reply)
targets = ab.parse_mentions(body)
# 模拟 worker 侧过滤：协调者=opencode，chain_path=[opencode]，from=opencode
chain_path = ["opencode"]
targets_f = [t for t in targets if t != "opencode"
             and c._revisit_allowed(t, chain_path, from_id="opencode")]
print("opencode 清洗后正文:", repr(body))
print("opencode 分派目标:", targets_f)
assert "grok" in targets_f and "hermes" in targets_f, "opencode 的分派 @ 必须存活"

# ---- 2. grok 完成工作后回报 opencode ----
grok_reply = (
    "The user is asking me to implement the core loop. Let me analyze...\n"
    "已完成核心循环。链式调度：@opencode 核心逻辑已完成，请安排下一步。"
)
body2 = rs.sanitize_reply(grok_reply)
targets2 = ab.parse_mentions(body2)
# grok 回报时 chain_path=[opencode, grok]，from=grok
chain_path2 = ["opencode", "grok"]
targets2_f = [t for t in targets2 if t != "grok"
              and c._revisit_allowed(t, chain_path2, from_id="grok")]
print("grok 清洗后正文:", repr(body2))
print("grok 回报目标:", targets2_f)
assert "opencode" in targets2_f, "grok 回报协调者的 @ 必须存活且不被防环挡"

# ---- 3. 确认 opencode 被重新唤醒（防环放行）----
assert c._revisit_allowed("opencode", ["opencode", "grok"], from_id="grok") is True

print("\nE2E_OK: 指挥->分派(2跳)->回报(3跳)->协调者重新唤醒 全链路打通")
td.cleanup()
