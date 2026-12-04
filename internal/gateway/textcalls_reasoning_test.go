package gateway

import (
	"encoding/json"
	"testing"
)

const xingReasonBlock = "<tool_call>Bash<param_key>command</param_key><param_value>ls -la</param_value><param_key>description</param_key><param_value>List files</param_value></tool_call>"
const xingReasonBlock2 = "<tool_call>Edit<param_key>path</param_key><param_value>a.md</param_value></tool_call>"
const xingReasonTools = `"tools":[{"type":"function","function":{"name":"Bash","parameters":{"type":"object","properties":{"command":{"type":"string"},"description":{"type":"string"}},"required":["command","description"]}}}]`

func reasonJSONString(s string) string {
	b, _ := json.Marshal(s)
	return string(b)
}

func reasonUp(reason string) string {
	return `{"id":"c1","object":"chat.completion","created":1,"model":"m","choices":[{"index":0,"message":{"role":"assistant","content":"","reasoning_content":` + reasonJSONString(reason) + `},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}}`
}

func reasonReq() string {
	return `{"model":"a/m","messages":[{"role":"user","content":"hi"}],` + xingReasonTools + `}`
}

// A Xing4.1-style call written into reasoning_content, content empty, stop,
// becomes a real call when the narrow rescue is on.
func TestReasoningWrittenCallWhole(t *testing.T) {
	old := reasoningCallsOn
	reasoningCallsOn = true
	defer func() { reasoningCallsOn = old }()
	up := reasonUp("thinking about it " + xingReasonBlock)
	text, calls, finish, raw := wholeChat(t, reasonReq(), "application/json", up)
	if finish != "tool_calls" {
		t.Fatalf("finish %q\n%s", finish, raw)
	}
	if len(calls) != 1 || calls[0].Function.Name != "Bash" {
		t.Fatalf("calls %v", calls)
	}
	var args map[string]any
	if json.Unmarshal([]byte(calls[0].Function.Arguments), &args) != nil || args["command"] != "ls -la" {
		t.Fatalf("args %s", calls[0].Function.Arguments)
	}
	_ = text
}

// Two written blocks in reasoning are drafts; neither is executed.
func TestReasoningWrittenCallTwoBlocks(t *testing.T) {
	old := reasoningCallsOn
	reasoningCallsOn = true
	defer func() { reasoningCallsOn = old }()
	up := reasonUp(xingReasonBlock + "\n" + xingReasonBlock2)
	_, calls, finish, _ := wholeChat(t, reasonReq(), "application/json", up)
	if finish != "stop" || len(calls) != 0 {
		t.Fatalf("two blocks: finish %q calls %v", finish, calls)
	}
}

// The opt-in is off by default: the same reply keeps the markup.
func TestReasoningWrittenCallOffByDefault(t *testing.T) {
	old := reasoningCallsOn
	reasoningCallsOn = false
	defer func() { reasoningCallsOn = old }()
	up := reasonUp(xingReasonBlock)
	_, calls, finish, _ := wholeChat(t, reasonReq(), "application/json", up)
	if finish != "stop" || len(calls) != 0 {
		t.Fatalf("off: finish %q calls %v", finish, calls)
	}
}
