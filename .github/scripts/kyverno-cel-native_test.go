package main

import (
	"encoding/json"
	"fmt"
	"strings"
	"testing"

	policies "github.com/kyverno/api/api/policies.kyverno.io/v1beta1"
	mpolengine "github.com/kyverno/kyverno/pkg/cel/policies/mpol/engine"
	engineapi "github.com/kyverno/kyverno/pkg/engine/api"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
)

func TestMutationResponseGuards(t *testing.T) {
	object := &unstructured.Unstructured{Object: map[string]interface{}{
		"apiVersion": "v1", "kind": "Pod",
		"metadata": map[string]interface{}{"name": "fixture"},
	}}
	changed := object.DeepCopy()
	changed.SetAnnotations(map[string]string{"unexpected": "change"})
	pass := *engineapi.RulePass("mutation", engineapi.Mutation, "pass", nil)
	skip := *engineapi.RuleSkip("mutation", engineapi.Mutation, "skip", nil)
	evaluationError := *engineapi.RuleError("evaluation", engineapi.Mutation, "error", fmt.Errorf("evaluation failed"), nil)
	tests := []struct {
		name      string
		rulesJSON string
		rules     []engineapi.RuleResponse
		resource  *unstructured.Unstructured
		patched   *unstructured.Unstructured
		expected  *unstructured.Unstructured
		errorText string
	}{
		{name: "explicit CREATE excludes UPDATE", rulesJSON: `[{"operations":["CREATE"]}]`, resource: object},
		{name: "all rules exclude UPDATE", rulesJSON: `[{"operations":["CREATE"]},{"operations":["DELETE"]}]`, resource: object},
		{name: "no resource rules", rulesJSON: `[]`, resource: object, errorText: "without operation constraints"},
		{name: "omitted operations", rulesJSON: `[{}]`, resource: object, errorText: "without explicit operations"},
		{name: "empty operations", rulesJSON: `[{"operations":[]}]`, resource: object, errorText: "without explicit operations"},
		{name: "one omitted rule", rulesJSON: `[{"operations":["CREATE"]},{}]`, resource: object, errorText: "without explicit operations"},
		{name: "wildcard operation", rulesJSON: `[{"operations":["*"]}]`, resource: object, errorText: "permitted operation"},
		{name: "UPDATE permitted", rulesJSON: `[{"operations":["UPDATE"]}]`, resource: object, errorText: "permitted operation"},
		{name: "later rule permits UPDATE", rulesJSON: `[{"operations":["CREATE"]},{"operations":["UPDATE"]}]`, resource: object, errorText: "permitted operation"},
		{name: "excluded but patch returned", rulesJSON: `[{"operations":["CREATE"]}]`, resource: object, patched: object, errorText: "unexpectedly returned a patch"},
		{name: "excluded but input omitted", rulesJSON: `[{"operations":["CREATE"]}]`, errorText: "omitted the resulting object"},
		{name: "excluded but input changed", rulesJSON: `[{"operations":["CREATE"]}]`, resource: changed, errorText: "changed the input resource"},
		{name: "excluded but expected output changed", rulesJSON: `[{"operations":["CREATE"]}]`, resource: object, expected: changed, errorText: "exact patched object differs"},
		{name: "explicit skip unchanged", rules: []engineapi.RuleResponse{skip}, resource: object},
		{name: "explicit skip changed", rules: []engineapi.RuleResponse{skip}, resource: changed, errorText: "changed the input resource"},
		{name: "evaluated match missing patch", rules: []engineapi.RuleResponse{pass}, resource: object, errorText: "omitted the resulting object"},
		{name: "pass and skip missing patch", rules: []engineapi.RuleResponse{skip, pass}, resource: object, errorText: "omitted the resulting object"},
		{name: "evaluation error with patch", rules: []engineapi.RuleResponse{evaluationError}, resource: object, patched: object, errorText: "native mutation error"},
		{name: "evaluation error without patch", rules: []engineapi.RuleResponse{evaluationError}, resource: object, errorText: "native mutation error"},
		{name: "matched exact patch", rules: []engineapi.RuleResponse{pass}, resource: object, patched: changed, expected: changed},
		{name: "matched unexpected patch", rules: []engineapi.RuleResponse{pass}, resource: object, patched: changed, errorText: "exact patched object differs"},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			var policy policies.MutatingPolicy
			rulesJSON := test.rulesJSON
			if rulesJSON == "" {
				rulesJSON = `[{"operations":["UPDATE"]}]`
			}
			if err := json.Unmarshal([]byte(`{"spec":{"matchConstraints":{"resourceRules":`+rulesJSON+`}}}`), &policy); err != nil {
				t.Fatal(err)
			}
			expected := test.expected
			if expected == nil {
				expected = object
			}
			response := mpolengine.EngineResponse{
				Resource: test.resource, PatchedResource: test.patched,
				Policies: []mpolengine.MutatingPolicyResponse{{Policy: &policy, Rules: test.rules}},
			}
			actual, err := mutationObject(testCase{
				ID: test.name, Operation: "UPDATE", Object: object, ExpectedPatched: expected,
			}, response)
			if test.errorText != "" {
				if err == nil || !strings.Contains(err.Error(), test.errorText) || actual != nil {
					t.Fatalf("expected rejection %q, got object %v, error %v", test.errorText, actual, err)
				}
			} else if err != nil || actual == nil {
				t.Fatalf("expected exact accepted object, got %v, error %v", actual, err)
			}
		})
	}
}
