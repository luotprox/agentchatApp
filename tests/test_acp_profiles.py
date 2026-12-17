#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 agents/acp_profiles 配置：字段完整、索引一致、无明文密钥、命令与官方一致。"""
import glob
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
base = os.path.join(ROOT, "agents", "acp_profiles")
profiles = {}
errs = []

files = sorted(glob.glob(os.path.join(base, "*", "acp.json")))
for f in files:
    try:
        d = json.load(open(f, encoding="utf-8"))
    except Exception as e:
        errs.append(f"JSON 解析失败 {f}: {e}")
        continue
    aid = d.get("id")
    if not aid:
        errs.append(f"缺少 id: {f}")
        continue
    profiles[aid] = d
    for key in ("label", "mode", "acp_cmd", "bins", "resolver", "protocol"):
        if key not in d:
            errs.append(f"{aid} 缺少字段 {key}")
    if d.get("mode") == "acp" and not d.get("acp_cmd"):
        errs.append(f"{aid} mode=acp 但 acp_cmd 为空")
    # enabled=false 对 mock 与 cli 占位是设计如此（非 ACP agent），不算错误。
    if not d.get("enabled") and d.get("mode") not in ("mock", "cli"):
        errs.append(f"{aid} enabled=false 且非 mock/cli，索引将标记禁用")

idx = json.load(open(os.path.join(base, "_index.json"), encoding="utf-8"))
idx_ids = sorted(a["id"] for a in idx["agents"])
dir_ids = sorted(profiles)
if dir_ids != idx_ids:
    errs.append(f"索引与目录不一致: dir={dir_ids} index={idx_ids}")

alltext = "".join(
    open(f, encoding="utf-8").read()
    for f in glob.glob(os.path.join(base, "**", "*"), recursive=True)
    if f.endswith((".json", ".md"))
)
for tok in ["sk-", "API_KEY=", "api_key=", "Bearer "]:
    if tok in alltext:
        errs.append(f"疑似明文密钥: {tok}")

expect = {
    "goose": "goose acp",
    "augment": "auggie --acp",
    "junie": "junie --acp true",
    "qoder": "qoder --acp",
    "gemini": "gemini --acp",
    "copilot": "copilot --acp --stdio",
    "hermes": "hermes acp",
    "opencode": "opencode acp",
    "grok": "grok agent stdio",
    "kimi": "kimi acp",
    "kiro": "kiro-cli acp",
}
for k, v in expect.items():
    actual = profiles.get(k, {}).get("acp_cmd")
    if actual != v:
        errs.append(f"{k} 命令不符: 期望 {v!r} 实际 {actual!r}")

print("profiles =", len(profiles), " index =", len(idx_ids))
for k in sorted(profiles):
    d = profiles[k]
    print("  {:<10} {:<5} {:<28} verified={}".format(
        k, d.get("mode"), repr(d.get("acp_cmd")), d.get("verified")))
print("ERRORS:", errs if errs else "NONE")
assert not errs, "ACP 配置校验失败"
print("ACP_PROFILES_OK")
