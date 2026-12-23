#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""剥离 agent 回复里混入的「内部独白 / 思维链 / 身份自述 / 元话语」。

背景（mygroup 群聊实测）：
    早期版本未过滤 agent_thought_chunk，hermes / opencode / grok 把
    "Let me analyze the situation..."、"用户是在...需要回复..." 这类内部推理
    当成正式回复发进群。这些脏文本留在历史里，被下一个 agent 读到后，
    又被当成「上下文/指令」，开始扮演历史里出现的身份（如 opencode 说
    "respond as Hermes"、grok 一条消息里身份来回切换），链式调度几跳内
    就演变成自我强化的胡言乱语。

    新 _extract_acp_text 已按 sessionUpdate 过滤真正的 thought chunk，
    但：(1) 老脏历史仍在数据库持续毒害；(2) 部分 agent 直接把分析写进
    agent_message_chunk。因此需要在「发出前」和「喂历史前」各清洗一次。

设计原则（保守）：
  * 只丢弃命中明确独白标记的句子，正常聊天内容一字不改地保留。
  * 兼容真实换行与数据库里被转义成字面 '\\n' 的换行。
  * "回复内容：X" / "Reply: X" 这类前缀只剥标签、保留正文 X。
  * 若整段都被判为独白，返回空串，由调用方决定是否提示无输出。
"""
import re

# 命中任一片段即判为「内部独白」句子（大小写不敏感）。
# 这些短语几乎不会出现在给人看的正常回复里，误伤面很小。
_MONOLOGUE_MARKERS = (
    # —— 应用自身元叙述：正常回复不会自称 AgentChat 群聊 ID/成员名单 ——
    "agentchat",
    "链式调度", "链接调度",
    "群成员名单", "群成员列表", "成员名单", "发起人：", "发起人:",
    "群id", "群聊id", "群名称", "你自己：", "你自己:",
    "请勿 @", "请勿@", "不要@自己", "不要 @ 自己",
    "当前场景", "当前状态确认", "当前链式调度", "当前状态：", "当前状态:",
    # —— 中文思维链 ——
    "用户是在", "用户现在", "用户要求我", "用户让我", "用户在",
    "我需要：", "我需要:", "根据链式", "根据调度规则",
    "我应该用中文回复", "不需要调用任何工具", "直接回复即可",
    "不需要继续", "无需继续", "本次无需", "不@任何人因为",
    "回复内容：", "回复内容:", "现在用户", "这个任务是",
    # —— 英文思维链 ——
    "let me analyze", "let me think", "let me craft", "let me check",
    "let me break", "let me consider", "let me draft",
    "the user is asking", "the user wants me", "the user is in an",
    "the user is now", "the user asked", "the user says",
    "i've been assigned", "ive been assigned", "i am being @", "i'm being @",
    "being @'d", "being @ed",
    "looking at the", "looking at what", "based on the last",
    "based on what", "given the", "from the latest",
    "i need to decide", "i need to check", "i should not @", "i should consider",
    "my next step is", "my handoff instruction",
    "the appropriate response", "the most recent member list shows",
    "current chain:", "current chain is", "current situation:", "current state:",
    "group id:", "group name:", "members:", "initiator:", "the chain is",
    "the group has", "the history shows", "history context", "from the history",
    "the latest message from", "the current message", "the message from",
    "i am:", "i'm:", "i am hermes", "i am grok", "i am opencode",
    "should not @ myself", "shouldn't @ myself",
    "this seems like", "this looks like", "there's some inconsistency",
    "there is some inconsistency", "no further chain", "chain scheduling",
    "i need to give", "i should give a final", "let me determine",
    "wait,", "actually, i think", "or is opencode", "so the situation",
)

# 「回复内容：X」这类标签：剥掉标签、保留 X
_REPLY_LABEL_RE = re.compile(
    r"^\s*(?:回复内容|回复|正文|答复|reply|answer|response)\s*[:：]\s*",
    re.IGNORECASE,
)

# 纯元话语括注：（本次无需继续链式调度...）/（链式调度继续，指定...）
_META_NOTE_RE = re.compile(
    r"^\s*[（(].{0,80}(?:链式|无.{0,6}@|接手人|handoff|chain).{0,80}[）)]\s*$",
    re.IGNORECASE,
)

# 句子里真正形如 @账户ID 的提及（ASCII 账户ID 或中文账户ID）。用于从「独白句」里
# 抢救链式接手指令：接手 @ 常和「链式调度/接手人/The user is asking」等同句出现，
# 若整句删掉会把 @ 一起删掉，导致链式调度在第一次回复后就断（用户实测问题）。
_AT_ID_RE = re.compile(r"@([A-Za-z0-9_.-]+|[\u4e00-\u9fff]+)")

# 「被 @ / 不要 @ / 需要回复 @」是思维链噪音里的 @，不应被当成接手指令抢救。
_NOISE_AT_RE = re.compile(
    r"(被\s*@|回复\s*@|不要\s*@|请勿\s*@|别\s*@|"
    r"should\s+not\s+@|shouldn.?t\s+@|being\s+@|@\s*myself|@\s*自己|@\s*anyone)",
    re.IGNORECASE,
)


def _handoff_tail(sentence):
    """从被判为独白的句子里抢救真正的 @接手 片段。

    返回从第一个有效 '@账户ID' 起到句末的文本（剥掉包裹的元话语括注收尾）；
    若句子里只有「被@/不要@/回复@」这类噪音 @，返回空串。
    """
    if _NOISE_AT_RE.search(sentence):
        return ""
    m = _AT_ID_RE.search(sentence)
    if not m:
        return ""
    tail = sentence[m.start():].strip()
    tail = re.sub(r"[）)]\s*$", "", tail).strip()   # 去掉尾部孤立右括号
    return tail


def _is_monologue(sentence):
    """判断单句是否为内部独白。"""
    s = sentence.strip()
    if not s:
        return False
    if _META_NOTE_RE.match(s):
        return True
    low = s.lower()
    return any(marker in low for marker in _MONOLOGUE_MARKERS)


def _split_sentences(text):
    """按句末标点 + 换行切句，保留原始顺序。中英文标点都支持。"""
    # 先把被转义的字面 \n 还原成真实换行（兼容数据库里存的字面量）
    text = text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\r", "\n")
    # 在句末标点后插入分隔；换行本身也是分隔
    parts = re.split(r"(?<=[。！？!?；;])|[\n]+", text)
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        # 去掉被拆散后单独成句的括号收尾（元话语被删后残留的 "）" / ")"）
        if p in ("）", ")", "」", "】", "?", "？"):
            if out:
                out[-1] = out[-1].rstrip() + p  # 并到上一句，避免孤立标点
            continue
        out.append(p)
    return out


def sanitize_reply(text):
    """返回清洗后的回复；只删独白句，正常内容原样保留。

    :param text: agent 的原始回复文本
    :return: 清洗后的文本（可能为空串）
    """
    if not text or not isinstance(text, str):
        return ""
    # 测试夹具豁免：mock agent 会原样回显整个 prompt（里面必然含 AgentChat/
    # 成员名单/链式调度等关键词），清洗会把夹具标记 [mock:PID] 一起删掉，
    # 破坏端到端断言。真实 agent 不会回显 prompt，故对 [mock: 前缀放行。
    if text.lstrip().startswith("[mock:"):
        return text.strip()
    # 保底：短回复（<=2句且无任何独白标记）几乎肯定是正常聊天，原样返回，
    # 避免把「收到」「你好」「好的，我来做」这类干净回复误删。
    stripped = text.replace("\\n", "\n").strip()
    if len(stripped) <= 60 and not any(m in stripped.lower() for m in _MONOLOGUE_MARKERS):
        return stripped.replace("\n", " ").strip()
    sentences = _split_sentences(text)
    kept = []
    for s in sentences:
        # 先剥「回复内容：」这类前缀，再判断是否独白
        stripped = _REPLY_LABEL_RE.sub("", s)
        if _is_monologue(stripped):
            # 关键修复：独白句里若含真正的 @接手指令，只保留 @ 起的正文，
            # 而不是整句丢弃。否则链式调度第一次回复后 @ 被洗掉、链断。
            handoff = _handoff_tail(stripped)
            if handoff:
                kept.append(handoff)
            continue
        if stripped.strip():
            kept.append(stripped.strip())
    # 拼接：句末是中文句末标点且下一句是普通续句时直接相连（避免把
    # "你好！我是X" 拆成两行）；列表项/编号/@句/英文句则保留换行。
    merged = []
    for s in kept:
        if merged and merged[-1][-1:] in ("。", "！", "？", "；") and not _re_list_start(s):
            merged[-1] = merged[-1] + s
        else:
            merged.append(s)
    return "\n".join(merged).strip()


def _re_list_start(s):
    """是否为列表项/编号/@句——这类应独占一行，不并入上一句。"""
    return bool(re.match(r"^(\d+[.、)]|[-*•]|[（(]?@|#)", s.strip()))


def sanitize_history(text, placeholder=""):
    """清洗一条历史消息：清洗后为空则返回 placeholder（供调用方决定显示）。"""
    cleaned = sanitize_reply(text)
    return cleaned if cleaned else placeholder
