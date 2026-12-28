// package main

// import (
// 	"os"
// 	"testing"
// 	"time"
// )

// func resetWatchState() {
// 	watchMu.Lock()
// 	watches = map[string]*groupWatch{}
// 	watchMu.Unlock()
// }

// func TestWatchdogRules(t *testing.T) {
// 	os.Setenv("AGENTCHAT_WATCHDOG", "1")
// 	defer os.Unsetenv("AGENTCHAT_WATCHDOG")
// 	resetWatchState()

// 	// 规则1：人类消息停止上一轮 —— 人类消息后 lastIsAgent=false，hops 归零，无待续接定时器。
// 	w := getWatch("g1")
// 	w.mu.Lock()
// 	w.lastIsAgent = true
// 	w.hops = 3
// 	w.mu.Unlock()
// 	watchdogOnGroupMessage(Message{GroupID: "g1", From: "1", Role: "", Content: "你好", ChainLimit: 6}, "1")
// 	w.mu.Lock()
// 	if w.lastIsAgent || w.hops != 0 || w.timer != nil {
// 		t.Fatalf("规则1失败: lastIsAgent=%v hops=%d timer=%v", w.lastIsAgent, w.hops, w.timer)
// 	}
// 	w.mu.Unlock()

// 	// 规则3前置：agent 无@且跳数未到 -> 排定定时器
// 	watchdogOnGroupMessage(Message{GroupID: "g1", From: "opencode", Role: "agent",
// 		Content: "收到", ChainLimit: 6, ChainPath: "opencode"}, "opencode")
// 	w.mu.Lock()
// 	if !w.lastIsAgent || w.hops != 1 || w.timer == nil {
// 		t.Fatalf("规则3排定失败: lastIsAgent=%v hops=%d timer=%v", w.lastIsAgent, w.hops, w.timer)
// 	}
// 	w.mu.Unlock()

// 	// agent 有@下一个 -> 不排定定时器（链在客户端正常继续）
// 	resetWatchState()
// 	w = getWatch("g2")
// 	watchdogOnGroupMessage(Message{GroupID: "g2", From: "alice", Role: "agent",
// 		Mentions: []string{"bob"}, Content: "@bob 继续", ChainLimit: 6, ChainPath: "alice"}, "alice")
// 	w.mu.Lock()
// 	if w.timer != nil {
// 		t.Fatal("agent 有@下一个时不应排定续接定时器")
// 	}
// 	w.mu.Unlock()

// 	// 跳数封顶：hops 达到 chainLimit -> 不排定
// 	resetWatchState()
// 	w = getWatch("g3")
// 	w.mu.Lock()
// 	w.hops = 5
// 	w.chainLimit = 6
// 	w.mu.Unlock()
// 	watchdogOnGroupMessage(Message{GroupID: "g3", From: "grok", Role: "agent",
// 		Content: "做完了", ChainLimit: 6, ChainPath: "opencode,grok"}, "grok")
// 	w.mu.Lock()
// 	if w.timer != nil {
// 		t.Fatal("达到跳数上限时不应排定续接定时器")
// 	}
// 	w.mu.Unlock()
// }

// func TestWatchdogThinkingCancelsTimer(t *testing.T) {
// 	os.Setenv("AGENTCHAT_WATCHDOG", "1")
// 	defer os.Unsetenv("AGENTCHAT_WATCHDOG")
// 	resetWatchState()

// 	w := getWatch("g4")
// 	watchdogOnGroupMessage(Message{GroupID: "g4", From: "hermes", Role: "agent",
// 		Content: "我来完成", ChainLimit: 6, ChainPath: "hermes"}, "hermes")
// 	w.mu.Lock()
// 	if w.timer == nil {
// 		t.Fatal("应先排定定时器")
// 	}
// 	w.mu.Unlock()

// 	// 新的 thinking 取消待续接
// 	watchdogOnStatus("g4", "opencode", "thinking")
// 	w.mu.Lock()
// 	if w.timer != nil || !w.thinking["opencode"] {
// 		t.Fatalf("thinking 应取消定时器并记录状态: timer=%v thinking=%v", w.timer, w.thinking)
// 	}
// 	w.mu.Unlock()

// 	// done 清除 thinking
// 	watchdogOnStatus("g4", "opencode", "done")
// 	w.mu.Lock()
// 	if w.thinking["opencode"] {
// 		t.Fatal("done 应清除 thinking 状态")
// 	}
// 	w.mu.Unlock()
// }

// func TestWatchdogDisabled(t *testing.T) {
// 	os.Setenv("AGENTCHAT_WATCHDOG", "0")
// 	defer os.Unsetenv("AGENTCHAT_WATCHDOG")
// 	resetWatchState()
// 	watchdogOnGroupMessage(Message{GroupID: "g5", From: "grok", Role: "agent",
// 		Content: "无@", ChainLimit: 6, ChainPath: "grok"}, "grok")
// 	w := getWatch("g5")
// 	w.mu.Lock()
// 	if w.timer != nil {
// 		t.Fatal("看门狗关闭时不应排定定时器")
// 	}
// 	w.mu.Unlock()
// }

// func TestWatchdogDelayParseMS(t *testing.T) {
// 	os.Setenv("AGENTCHAT_WATCHDOG_DELAY_MS", "300")
// 	defer os.Unsetenv("AGENTCHAT_WATCHDOG_DELAY_MS")
// 	if watchdogDelay() != 300*time.Millisecond {
// 		t.Fatalf("delay=%v", watchdogDelay())
// 	}
// }
