package gateway

import (
	"net/http"
	"testing"

	"github.com/yetone/magpie/internal/provider"
)

func TestModelRetiredNamesCurrentModel(t *testing.T) {
	const model = "muse-glimmer-1.5:free"
	tests := []struct {
		name   string
		status int
		body   string
		model  string
		want   bool
	}{
		{"bare current model retired", 410, "muse-glimmer-1.5:free has been retired", model, true},
		{"another model retired", 410, "gemini has been retired", model, false},
		{"current model named after another retirement", 410, `Model "gemini" has been retired; Model "muse-glimmer-1.5:free" is deprecated.`, model, true},
		{"model keyword current model deprecated", 400, "The model muse-glimmer-1.5:free is deprecated", model, true},
		{"current model only as replacement", 410, "gemini has been retired. Use muse-glimmer-1.5:free instead", model, false},
		{"multiple other models and current replacement", 410, `{"error":{"code":"model_retired","message":"gemini has been retired. exo-free was retired. Use muse-glimmer-1.5:free instead."}}`, model, false},
		{"generic before another named retirement", 410, "The model has been retired. Model gemini has been retired.", model, false},
		{"generic and marker after another named retirement", 410, `{"error":{"code":"model_retired","message":"Model gemini has been retired. The model has been retired. Use muse-glimmer-1.5:free instead."}}`, model, false},
		{"generic and later current retirement", 410, "The model has been retired. gemini has been retired. muse-glimmer-1.5:free has been retired.", model, true},
		{"qualified model named model is not generic", 410, "other/model has been retired", model, false},
		{"unavailable is not retirement", 410, "muse-glimmer-1.5:free is unavailable", model, false},
		{"unrelated 410", 410, "upstream request failed", model, false},
		{"quota exclusion", 410, "muse-glimmer-1.5:free has been retired. quota exceeded", model, false},
		{"policy refusal exclusion", 400, `{"error":{"code":"content_policy","message":"muse-glimmer-1.5:free has been retired"}}`, model, false},
		{"suffix of another model", 410, "other-muse-glimmer-1.5:free has been retired", model, false},
		{"qualified other model", 410, "other/muse-glimmer-1.5:free has been retired", model, false},
		{"generic model has been retired", 400, "The model has been retired", model, true},
		{"generic model_deprecated", 400, `{"error":"model_deprecated"}`, model, true},
		{"generic model_retired", 410, `{"error":"model_retired"}`, model, true},
		{"model_retired with other model name", 410, "gemini is gone (model_retired)", model, true},
		{"model_retired with another named retirement", 410, "gemini has been retired (model_retired)", model, false},
		{"model_retired quota excluded", 410, "model_retired: quota exceeded", model, false},
		{"generic ModelDeprecated", 410, `{"type":"error","error":{"type":"ModelDeprecated","message":"Model exo-free has been deprecated."}}`, "exo-free", true},
		{"generic names other model", 400, "The model gemini has been deprecated", model, false},
		{"legacy no model argument", 400, "The model exo-free has been deprecated", "", true},
		{"status 500 not retirement", 500, "muse-glimmer-1.5:free has been retired", model, false},
		{"zen 401 unchanged", 401, `{"type":"error","error":{"type":"ModelError","message":"Model glm-5-free is not supported"}}`, model, false},
		{"zen 401 current model", 401, `{"type":"error","error":{"type":"ModelError","message":"Model muse-glimmer-1.5:free is not supported"}}`, model, true},
		{"zen 401 unsupported format", 401, `{"type":"error","error":{"type":"ModelError","message":"Model glm-5-free is not supported for format anthropic"}}`, "glm-5-free", false},
		{"zen 401 invalid key", 401, `{"type":"error","error":{"type":"AuthError","message":"Invalid API key."}}`, "glm-5-free", false},
		{"OpenCode Go current model not included", 400, "Model hy4-flash-free isn't included in OpenCode Go.", "hy4-flash-free", true},
		{"OpenCode Go other model not included", 400, "Model hy4-flash-free isn’t included in OpenCode Go.", model, false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if tc.model == "" {
				if got := modelRetired(tc.status, []byte(tc.body)); got != tc.want {
					t.Fatalf("modelRetired(%d, %q) = %v, want %v", tc.status, tc.body, got, tc.want)
				}
				return
			}
			if got := modelRetired(tc.status, []byte(tc.body), tc.model); got != tc.want {
				t.Fatalf("modelRetired(%d, %q, %q) = %v, want %v", tc.status, tc.body, tc.model, got, tc.want)
			}
		})
	}
}

func TestModelRetiredProviderQualifiedName(t *testing.T) {
	// The configured ref "inferdex/inferdex/muse-glimmer-1.5:free" resolves
	// (provider.Resolve, first slash) to provider "inferdex" and model
	// "inferdex/muse-glimmer-1.5:free" — exactly what the upstream error names.
	const current = "inferdex/muse-glimmer-1.5:free"
	body := `inferdex: inferdex/muse-glimmer-1.5:free has been retired. Use inferdex/deepseek-v4.1-flash-1214-eco instead. (HTTP 410, model_retired)`
	if !modelRetired(410, []byte(body), current) {
		t.Fatal("provider-qualified current model should match")
	}
	if modelRetired(410, []byte(body), "inferdex/other-model") {
		t.Fatal("another model must not match")
	}
	if modelRetired(410, []byte(body), "muse-glimmer-1.5:free") {
		t.Fatal("bare suffix must not match a differently qualified model")
	}
}

func TestRetryableAndModelRefusedPassModel(t *testing.T) {
	const model = "muse-glimmer-1.5:free"
	body := []byte("muse-glimmer-1.5:free has been retired")
	if !retryable(410, body, model) {
		t.Fatal("retryable should treat the current model's retirement as retryable")
	}
	if retryable(410, []byte("gemini has been retired"), model) {
		t.Fatal("retryable must not accept another model's retirement")
	}
	if !modelRefused(410, body, model) {
		t.Fatal("modelRefused should accept the current model's retirement")
	}
	if modelRefused(410, []byte("gemini has been retired"), model) {
		t.Fatal("modelRefused must not accept another model's retirement")
	}
}

func TestRetirementRestsOnlyCurrentProviderModel(t *testing.T) {
	const pid = "inferdex-test"
	const model = "inferdex/muse-glimmer-1.5:free"
	body := []byte("inferdex: " + model + " has been retired")
	if !modelRetired(http.StatusGone, body, model) {
		t.Fatal("expected retirement match")
	}
	provider.Retire(pid, model)
	defer provider.Unretire(pid, model)
	if !provider.Retired(pid, model) {
		t.Fatal("current provider/model should be retired")
	}
	if provider.Retired(pid, "inferdex/deepseek-v4.1-flash-1214-eco") {
		t.Fatal("another model of the provider must not be retired")
	}
	if provider.Retired("other-provider", model) {
		t.Fatal("the same model on another provider must not be retired")
	}
}

// TestModelRetiredMarkerBoundary pins the false-positive boundary of the
// vendor's retirement codes (model_retired, model_deprecated,
// ModelDeprecated): the code is the vendor's authoritative answer about the
// model the request was made for, so a marker stands on its own. Prose only
// vetoes it when it explicitly points the retirement at another model —
// words like "gone" or "unavailable" are not retirement statements, so a
// body that merely mentions another model with them still retires the model
// asked for (and a real vendor retirement error keeps working).
func TestModelRetiredMarkerBoundary(t *testing.T) {
	const model = "muse-glimmer-1.5:free"
	tests := []struct {
		name   string
		status int
		body   string
		model  string
		want   bool
	}{
		{"marker with other model gone", 410, "gemini is gone (model_retired)", model, true},
		{"marker with other model unavailable", 400, `"model":"gpt-4o-mini","detail":"this model is unavailable (model_retired)"`, model, true},
		{"marker with other model retired", 410, "gemini has been retired (model_retired)", model, false},
		{"marker with other model sunset", 410, "gemini was sunset and no longer accepts requests. (model_retired)", model, false},
		{"marker with our model gone", 410, "muse-glimmer-1.5:free is gone (model_retired)", model, true},
		{"marker with our model retired", 410, "muse-glimmer-1.5:free has been retired", model, true},
		{"gone alone is no retirement", 410, "muse-glimmer-1.5:free is gone", model, false},
		{"unavailable alone is no retirement", 400, "muse-glimmer-1.5:free is unavailable", model, false},
		{"gone alone, other model", 410, "gemini is gone", model, false},
		{"marker with quota", 410, "model_retired: quota exceeded", model, false},
		{"marker with a policy refusal", 400, `{"error":{"code":"cyber_policy","message":"flagged. (model_retired)"}}`, model, false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := modelRetired(tc.status, []byte(tc.body), tc.model); got != tc.want {
				t.Fatalf("modelRetired(%d, %q, %q) = %v, want %v", tc.status, tc.body, tc.model, got, tc.want)
			}
		})
	}
}

// TestModelRetiredComparesNamesWithoutCase pins the identity the comparison
// uses: a vendor names its model in its own casing (and an agent may ask for
// GLM-5-Free what the catalog lists as glm-5-free), so the name in the body
// and the model of the request are compared without case — as magpie compares
// model ids everywhere a request turns on one (the trial route's gate,
// zcode's alias check). The ledger it writes stays keyed exactly
// (provider.Retire): a model rests under the listed id, never a fuzzy one.
func TestModelRetiredComparesNamesWithoutCase(t *testing.T) {
	tests := []struct {
		name    string
		status  int
		body    string
		current string
		want    bool
	}{
		{"plain, body upper, asked lower", 410, "GLM-5-Free has been retired", "glm-5-free", true},
		{"plain, body lower, asked upper", 410, "glm-5-free has been retired", "GLM-5-Free", true},
		{"plain, a different word is a different model", 410, "GLM-5-Turbo has been retired", "glm-5-free", false},
		{"qualified, body lower, asked upper", 410, "inferdex/deepseek-v4-pro has been retired", "INFERDEX/DeepSeek-V4-Pro", true},
		{"qualified, asked with another provider", 410, "inferdex/deepseek-v4-pro has been retired", "other/deepseek-v4-pro", false},
		{"opencode go, asked upper", 400, "Model hy4-flash-free isn't included in OpenCode Go.", "HY4-FLASH-FREE", true},
		{"zen 401, asked upper", 401, `{"type":"error","error":{"type":"ModelError","message":"Model glm-5-free is not supported"}}`, "GLM-5-FREE", true},
		{"marker needs no name", 410, `{"error":"model_retired"}`, "Any-Model", true},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := modelRetired(tc.status, []byte(tc.body), tc.current); got != tc.want {
				t.Fatalf("modelRetired(%d, %q, %q) = %v, want %v", tc.status, tc.body, tc.current, got, tc.want)
			}
		})
	}
}

// TestModelRetiredReadsEveryOpenCodeGoRefusal keeps, read against the current
// model, everything the old provider.OpenCodeNotIncluded matched: its regex
// asked for the words alone, so every shape it took — each apostrophe typed
// either way, "is not", the name in quotes — still retires the model asked
// for, and every mention in the body is read, not just the first.
func TestModelRetiredReadsEveryOpenCodeGoRefusal(t *testing.T) {
	const current = "hy4-flash-free"
	tests := []struct {
		name  string
		body  string
		model string
		want  bool
	}{
		{"straight apostrophe", "Model hy4-flash-free isn't included in OpenCode Go.", current, true},
		{"curly apostrophe", "Model hy4-flash-free isn’t included in OpenCode Go.", current, true},
		{"is not", "Model hy4-flash-free is not included in OpenCode Go.", current, true},
		{"name in double quotes", "Model \"hy4-flash-free\" isn't included in OpenCode Go.", current, true},
		{"name in backticks", "Model `hy4-flash-free` isn’t included in OpenCode Go.", current, true},
		{"quoted, another model", "Model \"hy3free\" is not included in OpenCode Go.", current, false},
		{"two mentions, ours second", "Model gemini isn't included in OpenCode Go. Model hy4-flash-free is not included in OpenCode Go.", current, true},
		{"two mentions, ours first", "Model hy4-flash-free isn't included in OpenCode Go. Model gemini is not included in OpenCode Go.", current, true},
		{"two mentions, neither ours", "Model gemini isn't included in OpenCode Go. Model gpt-4o is not included in OpenCode Go.", current, false},
		{"a retirement names another, ours is the refusal", "Model gemini has been retired. Model hy4-flash-free isn't included in OpenCode Go.", current, true},
		{"vendor words around it", `{"error":{"message":"OpenCode Go: Model hy4-flash-free isn't included in OpenCode Go. See the models it includes at ... — OpenCode Go doesn't serve hy4-flash-free: pick a model the OpenCode Go provider lists"}}`, current, true},
		{"not our model", "Model hy4-flash-free isn't included in OpenCode Go.", "muse-glimmer-1.5:free", false},
		{"isn't alone names no model", "tools aren't included in this request", current, false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := modelRetired(400, []byte(tc.body), tc.model); got != tc.want {
				t.Fatalf("modelRetired(400, %q, %q) = %v, want %v", tc.body, tc.model, got, tc.want)
			}
		})
	}
}
