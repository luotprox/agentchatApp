// package main

// // 长对话看门狗（用户规则，仅 daemon 模式有效）：
// //  1. 上一句由人类用户发出 -> 停止上一轮（取消待触发的续接）。
// //  2. 人类 @ 某 agent -> 该 agent 照常开启新一轮（现有唤醒链路，不干预）。
// //  3. 上一句由 agent 发出、且它没有 @ 下一个用户、且当前没有 agent 处于 thinking
// //     -> 超过 10 秒后，由"说出上一句的那个 agent"继续操作，并提醒它 @ 下一个 agent；
// //        续接受跳数 chain_limit 封顶。
// //
// // daemon 模式下，群聊新消息本身即唤醒全部绑定 agent，看门狗只作
// // 对"agent 无 @ 接力"的续接提醒，不再作为唯一唤醒入口。
// // ondemand 模式下看门狗保持原有行为（由 ondemand worker 自行处理）。

// // 只放在后端实现：后端是消息中枢，天然知道所有消息、agent 在线连接、thinking 状态，
// // 以及（ondemand 模式）按需拉起 worker 的能力；daemon 短命 worker 看不到全局状态。

// import (
// 	"log"
// 	"strconv"
// 	"sync"
// 	"time"
// )

// // watchdogEnabled 是否开启长对话看门狗。AGENTCHAT_WATCHDOG=0 关闭。
// func watchdogEnabled() bool {
// 	return getEnv("AGENTCHAT_WATCHDOG", "1") != "0"
// }

// // watchdogDelay 续接触发延迟：默认 10 秒。
// // 测试可用 AGENTCHAT_WATCHDOG_DELAY_MS=300 加速，或用 AGENTCHAT_WATCHDOG_DELAY=秒 覆盖。
// func watchdogDelay() time.Duration {
// 	if ms := getEnv("AGENTCHAT_WATCHDOG_DELAY_MS", ""); ms != "" {
// 		if n, err := strconv.Atoi(ms); err == nil && n > 0 {
// 			return time.Duration(n) * time.Millisecond
// 		}
// 	}
// 	if s := getEnv("AGENTCHAT_WATCHDOG_DELAY", ""); s != "" {
// 		if n, err := strconv.Atoi(s); err == nil && n > 0 {
// 			return time.Duration(n) * time.Second
// 		}
// 	}
// 	return 10 * time.Second
// }

// const watchdogDefaultLimit = 6

// // groupWatch 单个群的长对话状态机。
// type groupWatch struct {
// 	mu          sync.Mutex
// 	lastFrom    string          // 上一句消息的发送者
// 	lastIsAgent bool            // 上一句是否由 agent 产生
// 	hops        int             // 本轮已产生的 agent 回复数（人类消息重置为 0）
// 	chainLimit  int             // 本轮跳数上限
// 	chainPath   string          // 本轮 chain_path（逗号分隔），供续接透传防环
// 	coordinator string          // 链协调者（chain_path[0]），续接消息以它名义发出以通过防环
// 	timer       *time.Timer     // 待触发的续接定时器
// 	gen         uint64          // 代次：任何新消息都递增，使旧定时器失效
// 	thinking    map[string]bool // 本群正在 thinking 的 agent
// }

// var (
// 	watchMu sync.Mutex
// 	watches = map[string]*groupWatch{}
// )

// func getWatch(groupID string) *groupWatch {
// 	watchMu.Lock()
// 	defer watchMu.Unlock()
// 	w := watches[groupID]
// 	if w == nil {
// 		w = &groupWatch{thinking: map[string]bool{}, chainLimit: watchdogDefaultLimit}
// 		watches[groupID] = w
// 	}
// 	return w
// }

// func firstChainAccount(path string) string {
// 	for _, p := range splitComma(path) {
// 		if p != "" {
// 			return p
// 		}
// 	}
// 	return ""
// }

// func splitComma(s string) []string {
// 	out := []string{}
// 	start := 0
// 	for i := 0; i <= len(s); i++ {
// 		if i == len(s) || s[i] == ',' {
// 			out = append(out, s[start:i])
// 			start = i + 1
// 		}
// 	}
// 	return out
// }

// func (w *groupWatch) stopTimerLocked() {
// 	w.gen++
// 	if w.timer != nil {
// 		w.timer.Stop()
// 		w.timer = nil
// 	}
// }

// // watchdogOnGroupMessage 在每条群消息入库并广播后调用，维护状态机并按需排定续接。
// // fromID 为发送者，msg 携带 role/mentions/chain_limit/chain_path。
// func watchdogOnGroupMessage(msg Message, fromID string) {
// 	if !watchdogEnabled() || msg.GroupID == "" {
// 		return
// 	}
// 	w := getWatch(msg.GroupID)
// 	w.mu.Lock()
// 	defer w.mu.Unlock()

// 	// 任何新消息都使之前的待续接失效。
// 	w.stopTimerLocked()

// 	limit := msg.ChainLimit
// 	if limit <= 0 {
// 		limit = watchdogDefaultLimit
// 	}
// 	w.chainLimit = limit
// 	if msg.ChainPath != "" {
// 		w.chainPath = msg.ChainPath
// 	}
// 	if w.coordinator == "" {
// 		w.coordinator = firstChainAccount(msg.ChainPath)
// 	}

// 	// 规则 1：人类消息 -> 停止上一轮。
// 	if msg.Role != "agent" {
// 		w.lastIsAgent = false
// 		w.lastFrom = ""
// 		w.hops = 0
// 		w.chainPath = ""
// 		w.coordinator = ""
// 		return
// 	}

// 	// 规则 3 前置：agent 消息。
// 	w.lastIsAgent = true
// 	w.lastFrom = fromID
// 	w.hops++

// 	// agent 已 @ 下一个用户 -> 链在客户端正常继续，无需看门狗。
// 	if len(msg.Mentions) > 0 {
// 		return
// 	}

// 	// agent 没有 @ 下一个：达到跳数上限则彻底停止，不再续接。
// 	if w.hops >= w.chainLimit {
// 		log.Printf("[长对话] 群 %s 已到跳数上限 %d，停止续接", msg.GroupID, w.chainLimit)
// 		return
// 	}

// 	// 若在触发前有人开始思考，fire 时会再次校验；这里先排定定时器。
// 	w.scheduleLocked(msg.GroupID)
// }

// func (w *groupWatch) scheduleLocked(groupID string) {
// 	gen := w.gen
// 	delay := watchdogDelay()
// 	log.Printf("[长对话] 群 %s 上一句(%s)未@接力，%v 后若无人思考则由其继续", groupID, w.lastFrom, delay)
// 	w.timer = time.AfterFunc(delay, func() { w.fire(groupID, gen) })
// }

// // watchdogOnStatus 用 agent_status 维护"谁在思考"。新的 thinking 会取消待续接（有人在干活）。
// func watchdogOnStatus(groupID, from, status string) {
// 	if !watchdogEnabled() || groupID == "" || from == "" {
// 		return
// 	}
// 	w := getWatch(groupID)
// 	w.mu.Lock()
// 	defer w.mu.Unlock()
// 	switch status {
// 	case "thinking":
// 		w.thinking[from] = true
// 		w.stopTimerLocked() // 有人在思考 -> 中止上一轮的续接倒计时
// 	case "done", "error":
// 		delete(w.thinking, from)
// 	}
// }

// func (w *groupWatch) fire(groupID string, gen uint64) {
// 	w.mu.Lock()
// 	if gen != w.gen || w.timer == nil {
// 		w.mu.Unlock()
// 		return // 已被新消息/新 thinking 取消
// 	}
// 	w.timer = nil

// 	// 规则 3 的三个条件在触发时刻重新校验。
// 	if !w.lastIsAgent || w.lastFrom == "" || len(w.thinking) > 0 || w.hops >= w.chainLimit {
// 		w.mu.Unlock()
// 		return
// 	}
// 	target := w.lastFrom
// 	coord := w.coordinator
// 	limit := w.chainLimit
// 	depth := w.hops
// 	// 续接提醒的 chain_path 故意留空：目标 agent 本身已在原路径里，若带上会让
// 	// 客户端 _revisit_allowed 把这条"自己人派活"当成环而挡掉。续接的深度/跳数
// 	// 由 msg_type=chain:N 与 chain_limit 继续承载，worker 会重新把 target 追加进路径。
// 	w.mu.Unlock()

// 	log.Printf("[长对话] 群 %s 触发续接：由 %s 继续（第 %d/%d 跳）", groupID, target, depth+1, limit)
// 	sendWatchdogNudge(groupID, target, coord, "", depth, limit)
// }

// // sendWatchdogNudge 把"续接提醒"送回目标 agent。
// // daemon 模式：只写该 agent 的连接（不入库、不计未读、不打扰真人 GUI）。
// // ondemand 模式（或目标离线但有本地绑定）：按需拉起一次性 worker。
// func sendWatchdogNudge(groupID, target, coord, path string, depth, limit int) {
// 	content := "【续接提醒·第 " + strconv.Itoa(depth+1) + " 跳】你上一条回复没有 @ 下一个接手人，" +
// 		"当前也没有其他 agent 在处理。请继续推进当前任务，并在回复正文里明确 @ 群成员名单中的下一位接手人，写清要他做什么，" +
// 		"把任务接力下去；只有当任务确实已全部完成时，才给出最终结论并不 @ 任何人。"
// 	from := coord
// 	if from == "" || from == target {
// 		from = "system"
// 	}
// 	// msg_type 的 chain 深度必须 < chainLimit，否则客户端 auto_wake_reply 会因
// 	// chain_depth>=max_depth 直接丢弃续接。depth(=hops) 已由 fire 保证 < limit。
// 	msgType := "chain:" + strconv.Itoa(depth)

// 	clientsMu.RLock()
// 	conn, ok := agentClients[target]
// 	clientsMu.RUnlock()
// 	if ok && conn != nil {
// 		out := Message{
// 			Type:       "group_msg",
// 			From:       from,
// 			To:         groupID,
// 			GroupID:    groupID,
// 			Room:       groupID,
// 			Content:    content,
// 			Mentions:   []string{target},
// 			MsgType:    msgType,
// 			ChainLimit: limit,
// 			ChainPath:  path,
// 			Time:       nowStr(),
// 		}
// 		if err := conn.WriteJSON(out); err != nil {
// 			log.Printf("[长对话] 续接提醒发送失败 [%s]: %v", target, err)
// 			conn.Close()
// 		}
// 		return
// 	}

// 	// 目标不在线（ondemand 或掉线）：有本地绑定则拉起一次性 worker。
// 	if hasLocalBinding(target) {
// 		spawnOnDemandWorker(target, groupID, from, content, path, depth, limit, nowStr())
// 	}
// }
