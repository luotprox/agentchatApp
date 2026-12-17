#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""agent 回复清洗回归：思维链/身份自述不外泄，正常内容与 @ 句保留。

背景：mygroup 群聊曾出现 opencode 自称 Hermes、grok 一条消息里身份来回切换，
根因是旧版本把内部独白 ("Let me analyze..."/"我是 hermes") 当回复发进群，
后续 agent 又把这些脏历史当指令，链式调度下自我强化。本测试锁定清洗行为。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))

import reply_sanitize as rs

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


# --- 1. 干净回复不得误伤 ---
for clean in (
    "收到",
    "好的，我这就去做",
    "你好！我是 Hermes Agent，收到你的问候了。",
    "@opencode 你来处理吧",
    "已为你在 ~/桌面 创建了空文件 hello.c。",
):
    check(f"干净回复原样保留: {clean[:14]}", rs.sanitize_reply(clean) == clean,
          f"得到 {rs.sanitize_reply(clean)!r}")

# --- 2. 中文思维链被剥离，只留正文 ---
zh = ("用户是在AgentChat群聊中被@了，需要回复@hermes你好。群聊ID mygroup，成员名单有1、2、grok。\n\n"
      "根据链式调度规则，不要@自己。\n\n"
      "这是一个简单的问候回复，不需要继续调度其他agent。\n\n"
      "你好！我是 Hermes Agent，收到你的问候了。")
out = rs.sanitize_reply(zh)
check("中文思维链开头被剥离", "用户是在" not in out and "链式调度" not in out, out[:120])
check("中文正文保留", "你好！我是 Hermes Agent" in out, out[:120])

# --- 3. 英文思维链被剥离 ---
en = ("The user is asking me to respond as Hermes in an AgentChat group. Let me analyze the situation:\n\n"
      "1. I'm being @'d as Hermes\n"
      "2. The current chain is 1/6\n\n"
      "Let me craft a Chinese response.\n\n"
      "收到，任务已明确，我来处理。")
out = rs.sanitize_reply(en)
check("英文思维链被剥离", "Let me analyze" not in out and "current chain" not in out.lower(), out[:120])
check("英文后正文保留", "收到，任务已明确" in out, out[:120])

# --- 4. 身份自述独白被剥离 ---
id_text = ("I am: hermes\nI should not @ myself\n"
           "我是hermes，成员名单是1、2、grok、opencode，发起人是1，我不能@自己。\n"
           "好的，我现在开始处理游戏渲染部分。")
out = rs.sanitize_reply(id_text)
check("身份自述独白被剥离", "I am: hermes" not in out and "发起人是1" not in out, out[:120])
check("身份自述后正文保留", "游戏渲染部分" in out, out[:120])

# --- 5. @ 调度句必须保留（链式调度依赖它） ---
chain = "收到！我是 grok。\n@opencode 你是下一个接手人，请继续。\n（链式调度继续，指定 hermes 接手。）"
out = rs.sanitize_reply(chain)
check("@ 调度句保留", "@opencode" in out, out)
check("链式调度元话语括注剥离", "链式调度继续" not in out, out)

# --- 6. 字面 \n（数据库里被转义的换行）也能清洗 ---
escaped = ("用户是在AgentChat群聊中被@了，需要回复。\\n\\n"
           "根据链式调度规则，不要@自己。\\n\\n"
           "你好，收到你的消息了。")
out = rs.sanitize_reply(escaped)
check("字面 \\n 换行被识别清洗", "用户是在" not in out and "你好，收到" in out, out)

# --- 6b. 关键回归：含链式关键词的接手句里，@ 不能被整句删掉（否则链第一次就断） ---
for handoff in (
    "根据链式调度规则，接手人是 @grok，请继续实现游戏逻辑。",
    "我已确定主题为太空射击。链式调度继续，@grok 和 @hermes 请分头实现。",
    "好的，框架已搭好。（链式调度继续，指定 @grok 接手）请继续。",
    "The user is asking me to command agents. @grok please implement.",
):
    out = rs.sanitize_reply(handoff)
    check(f"接手@保留: {handoff[:16]}", "@grok" in out, out)

# 噪音里的 @（被@/不要@/回复@）不应被误当成接手指令抢救出来
noise = "用户是在群里被@了，不要@自己，直接回复@hermes你好。"
out = rs.sanitize_reply(noise)
check("噪音@不被抢救", "被@" not in out and "@hermes" not in out, out)

# --- 7. 整段都是独白时返回空串（调用方有保底 or reply.strip()） ---
pure = ("Let me analyze the situation.\n"
        "The user is asking me to respond in an AgentChat group.\n"
        "I need to decide whether to continue the chain.")
check("纯独白返回空串", rs.sanitize_reply(pure) == "", repr(rs.sanitize_reply(pure)))

# --- 8. sanitize_history 占位符 ---
check("sanitize_history 空时给占位", rs.sanitize_history(pure, "[已省略]") == "[已省略]")

# --- 9. 接线静态检查（两处出口 + 历史格式化） ---
src = open(os.path.join(ROOT, "agents", "agent_client.py"), encoding="utf-8").read()
check("私聊出口接入清洗", src.count("reply_sanitize.sanitize_reply(reply)") >= 2,
      f"出现 {src.count('reply_sanitize.sanitize_reply(reply)')} 次")
check("群历史格式化接入清洗", "reply_sanitize.sanitize_reply(content)" in src)
check("身份锚定 prompt 存在", "不要扮演" in src or "身份固定" in src or "忽略" in src)

passed = sum(1 for _, c in results if c)
failed = len(results) - passed
print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(0 if failed == 0 else 1)
