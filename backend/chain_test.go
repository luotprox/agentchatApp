// package main

// import "testing"

// func TestChainRevisitAllowed(t *testing.T) {
// 	cases := []struct {
// 		name, who, path, from string
// 		want                  bool
// 	}{
// 		{"not in path", "hermes", "opencode", "opencode", true},
// 		{"worker reports coordinator", "opencode", "opencode,grok", "grok", true},
// 		{"coordinator re-dispatches", "grok", "opencode,grok", "opencode", true},
// 		{"worker-to-worker loop blocked", "grok", "opencode,grok,hermes", "hermes", false},
// 		{"human repeat @ blocked", "alice", "alice", "human", false},
// 	}
// 	for _, c := range cases {
// 		got := chainRevisitAllowed(c.who, c.path, c.from)
// 		if got != c.want {
// 			t.Errorf("%s: chainRevisitAllowed(%q,%q,%q)=%v want %v",
// 				c.name, c.who, c.path, c.from, got, c.want)
// 		}
// 	}
// }
