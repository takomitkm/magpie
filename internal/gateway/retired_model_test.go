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
