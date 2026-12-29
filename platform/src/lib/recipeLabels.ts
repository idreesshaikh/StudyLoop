import { upperFirst } from "./uiText.ts";

/* Plain titles for the analysis recipes the protocol can name. The analysis tests
 * (test_analysis_recipes.py) fail when a recipe has none here. */
const RECIPE_LABELS: Record<string, string> = {
  "agent-interaction-dynamics": "Agent interaction dynamics",
  "ai-review-behavior": "Captured inline-suggestion actions",
  "code-quality-by-condition": "Code quality by condition",
  control_arm_audit: "Check for AI use",
  correlation: "Relations with the main measure",
  "fatigue-by-condition": "Fatigue by condition",
  "gaze-by-condition": "Time and gaze",
  "mean-comparison": "Mean comparison (t-test or ANCOVA)",
  "meyer-fragmentation": "Work fragmentation",
  "paired-nonparametric": "Paired comparison (non-parametric)",
  "paste-behavior": "Paste behavior",
  "stuck-episodes": "Stuck episodes",
  "task-outcome-by-condition": "Task outcome by condition",
  "tlx-debrief": "Workload debrief (NASA-TLX)",
  "two-group-nonparametric": "Two-group comparison (non-parametric)",
  "two-proportion": "Two-proportion comparison",
  "typed-measures": "Questionnaires, results and areas",
  "ziegler-acceptance-rate": "Captured inline-suggestion accept counts",
};

/** A recipe id as a researcher reads it; an unknown id is humanised. */
export function recipeLabel(id: string): string {
  const known = RECIPE_LABELS[id];
  if (known) return known;
  return upperFirst(id.replace(/[-_]+/g, " ").trim());
}
