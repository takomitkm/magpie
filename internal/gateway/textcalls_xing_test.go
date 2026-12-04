package gateway

import (
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/yetone/magpie/internal/provider"
)

// xingBash is XingChen's Xing4.1-Preview writing its call into the text,
// as it did in a long ZCode session through siliconflow: the tool's name
// after <tool_call>, then <param_key>/<param_value> pairs — GLM's shape
// with the pair's tags spelled differently.
const xingBash = "<tool_call>Bash<param_key>command</param_key><param_value>ls -la</param_value><param_key>description</param_key><param_value>List files</param_value></tool_call>"

// xingTools offers the tool names XingChen's block spells: its call says
// "Bash" with a capital B.
const xingTools = `"tools":[{"type":"function","function":{"name":"Bash","parameters":{"type":"object"}}},{"type":"function","function":{"name":"edit","parameters":{"type":"object"}}}]`

// A XingChen block in a relayed Chat stream becomes a real call, tags
// split across chunks; the markup never reaches the client.
func TestXingTextCallChat(t *testing.T) {
	text, calls, finish, raw := relayedChat(t, `{"model":"a/m","stream":true,"messages":[{"role":"user","content":"hi"}],`+xingTools+`}`,
		chunkOf("Checking.\n<tool_call>Bash<param_"), chunkOf("key>command</param_key><param_value>ls -la</param_value>"),
		chunkOf("<param_key>description</param_key><param_value>List files</param_value></tool_call>"), stopChunk)
	if text != "Checking.\n" || calls["Bash"] != `{"command":"ls -la","description":"List files"}` || finish != "tool_calls" {
		t.Fatalf("text %q calls %v finish %q", text, calls, finish)
	}
	if strings.Contains(raw, "param_key") || strings.Contains(raw, "tool_call>") {
		t.Fatalf("markup reached the client: %s", raw)
	}
}

// The same block through the Messages endpoint, streamed and whole.
func TestXingTextCallMessages(t *testing.T) {
	fresh(t)
	up := sse(chunkOf("<tool_call>Bash<param_key>command</param_key><param_value>ls -la</param_value></tool_call>"), stopChunk, `data: [DONE]`)
	a := &scripted{replies: []reply{{200, "text/event-stream", up}}}
	scriptedOn(t, "a", provider.Chat, a)
	for _, stream := range []string{"true", "false"} {
		a.replies = []reply{{200, "text/event-stream", up}}
		rec := httptest.NewRecorder()
		New().Handler().ServeHTTP(rec, httptest.NewRequest("POST", "/v1/messages", strings.NewReader(
			`{"model":"a/m","max_tokens":100,"stream":`+stream+`,"messages":[{"role":"user","content":"hi"}],"tools":[{"name":"Bash","input_schema":{"type":"object"}}]}`)))
		body := rec.Body.String()
		if rec.Code != 200 || strings.Contains(body, "param_key") || !strings.Contains(body, `"tool_use"`) || !strings.Contains(body, `"stop_reason":"tool_use"`) {
			t.Fatalf("messages stream=%s %d %s", stream, rec.Code, body)
		}
	}
}

// A value that is JSON is kept as JSON, the way GLM's template writes it:
// the timeout stays a number.
func TestXingTextCallValueTypes(t *testing.T) {
	_, calls, finish, _ := relayedChat(t, `{"model":"a/m","stream":true,"messages":[{"role":"user","content":"hi"}],`+xingTools+`}`,
		chunkOf("<tool_call>Bash<param_key>command</param_key><param_value>ls</param_value><param_key>timeout</param_key><param_value>60000</param_value></tool_call>"), stopChunk)
	if finish != "tool_calls" || calls["Bash"] != `{"command":"ls","timeout":60000}` {
		t.Fatalf("calls %v finish %q", calls, finish)
	}
	var args map[string]any
	if err := json.Unmarshal([]byte(calls["Bash"]), &args); err != nil || args["timeout"] != float64(60000) {
		t.Fatalf("timeout is not a number: %v %v", args["timeout"], err)
	}
}

// Two XingChen blocks in a row are both made.
func TestXingTextCallTwoCalls(t *testing.T) {
	_, calls, finish, raw := relayedChat(t, `{"model":"a/m","stream":true,"messages":[{"role":"user","content":"hi"}],`+xingTools+`}`,
		chunkOf("<tool_call>Bash<param_key>command</param_key><param_value>ls</param_value></tool_call>\n<tool_call>edit<param_key>path</param_key><param_value>a.md</param_value></tool_call>"), stopChunk)
	if finish != "tool_calls" || calls["Bash"] != `{"command":"ls"}` || calls["edit"] != `{"path":"a.md"}` || strings.Contains(raw, "param_key") {
		t.Fatalf("calls %v finish %q\n%s", calls, finish, raw)
	}
}

// A XingChen block naming a tool the request didn't offer stays text.
func TestXingTextCallUnofferedLeftAsText(t *testing.T) {
	block := "<tool_call>rm_rf<param_key>path</param_key><param_value>/</param_value></tool_call>"
	text, calls, finish, _ := relayedChat(t, `{"model":"a/m","stream":true,"messages":[{"role":"user","content":"hi"}],`+textCallTools+`}`,
		chunkOf("Like this: "+block), stopChunk)
	if text != "Like this: "+block || len(calls) != 0 || finish != "stop" {
		t.Fatalf("text %q calls %v finish %q", text, calls, finish)
	}
}
