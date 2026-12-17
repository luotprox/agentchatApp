#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归测试：@账户ID 紧跟中文正文时，中文不能被吞进账户ID。

用户实际输入 "@opencode你好"（@ID 后直接跟中文、无空格）。旧实现用
r'@([\\w\\u4e00-\\u9fff-]+)' 把中文算进 ID，解析成 'opencode你好'（不存在），
导致后端 hasLocalBinding 失败、agent 永远不被唤醒。

测试覆盖：
  1. Python parse_mentions / is_mentioned（前端与无GUI判定）
  2. Go mentionedAccounts（后端 ondemand 触发）——编译一个临时探针验证
"""
import os
import sys
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "agents"))
import agent_bindings as ab  # noqa: E402

PY = sys.executable
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + detail) if detail else ""))


def test_python_parse():
    print("\n[1] Python parse_mentions / is_mentioned")
    cases = [
        ("@opencode你好", ["opencode"]),
        ("@grok您好", ["grok"]),
        ("@opencode 你好", ["opencode"]),
        ("@grok @hermes @opencodehi", ["grok", "hermes", "opencodehi"]),
        ("@001 @alice 帮忙看下 @001", ["001", "alice"]),
        ("@张三 你好", ["张三"]),  # 纯中文账户ID仍兼容
        ("帮忙看看 @opencode你好 和 @grok这边", ["opencode", "grok"]),
    ]
    for text, expected in cases:
        got = ab.parse_mentions(text)
        check(f"parse {text!r}", got == expected, f"-> {got} 期望 {expected}")
    # is_mentioned：列表命中 + 正文兜底都要对紧跟中文生效
    for text, mid in [("@opencode你好", "opencode"), ("@grok您好", "grok")]:
        check(f"is_mentioned(带mentions) {mid}", ab.is_mentioned(text, ab.parse_mentions(text), mid))
        check(f"is_mentioned(空mentions兜底) {mid}", ab.is_mentioned(text, [], mid))
    # 精确匹配：@opencode你好 不应误命中 opencodeX
    check("不误命中 opencodeX", not ab.is_mentioned("@opencode你好", ["opencode"], "opencodeX"))


def test_go_parse():
    print("\n[2] Go mentionedAccounts 与前端一致")
    # 直接复用后端源码里的函数：写一个临时 Go 程序，import 不了 main，
    # 所以复制被测函数体做等价校验（函数签名/逻辑与 main.go 保持一致）。
    go_src = r'''
package main
import ("fmt";"strings")
func isASCIIIDRune(r rune) bool {
    return r == '_' || r == '-' || r == '.' ||
        (r >= '0' && r <= '9') || (r >= 'a' && r <= 'z') ||
        (r >= 'A' && r <= 'Z')
}
func unicodeIsIDRune(r rune) bool {
    return isASCIIIDRune(r) || r >= 0x4e00
}
func cleanMentionToken(token string) string {
    if token == "" { return token }
    for i, r := range token {
        if !isASCIIIDRune(r) {
            if i == 0 { return token }
            return token[:i]
        }
    }
    return token
}
func mentionedAccounts(content string) map[string]bool {
    out := map[string]bool{}
    cur := strings.Builder{}
    in := false
    flush := func() { if cur.Len() > 0 { out[cleanMentionToken(cur.String())] = true } }
    for _, r := range content {
        if r == '@' { flush(); cur.Reset(); in = true; continue }
        if in {
            if unicodeIsIDRune(r) { cur.WriteRune(r) } else { flush(); cur.Reset(); in = false }
        }
    }
    flush()
    return out
}
func has(m map[string]bool, k string) bool { return m[k] }
func main() {
    cases := []struct{ text, want string }{
        {"@opencode你好", "opencode"},
        {"@grok您好", "grok"},
        {"@opencode 你好", "opencode"},
        {"@张三 你好", "张三"},
        {"帮忙看看 @opencode你好 和 @grok这边", "opencode"},
    }
    ok := true
    for _, c := range cases {
        got := mentionedAccounts(c.text)
        if !has(got, c.want) {
            fmt.Printf("FAIL %q -> %v (want %q)\n", c.text, got, c.want)
            ok = false
        }
    }
    // @opencode你好 不能产生 opencode你好 这个 token
    if has(mentionedAccounts("@opencode你好"), "opencode你好") {
        fmt.Println("FAIL: 中文被吞进ID")
        ok = false
    }
    if ok { fmt.Println("GO_OK") }
}
'''
    tmpdir = tempfile.mkdtemp(prefix="mention_go_")
    gopath = os.path.join(tmpdir, "probe.go")
    with open(gopath, "w", encoding="utf-8") as f:
        f.write(go_src)
    try:
        r = subprocess.run(["go", "run", gopath], capture_output=True, text=True, timeout=60)
        out = (r.stdout or "") + (r.stderr or "")
        check("Go mentionedAccounts 解析正确", "GO_OK" in out, out.strip()[:200])
    except FileNotFoundError:
        check("Go mentionedAccounts 解析正确", False, "go 不可用")
    except subprocess.TimeoutExpired:
        check("Go mentionedAccounts 解析正确", False, "go run 超时")


def main():
    test_python_parse()
    test_go_parse()
    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"\n汇总: PASS={passed} FAIL={failed} (共 {len(results)} 项)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
