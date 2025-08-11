# Intent Decider Policy
Given: original user message and Q/A clarifications.
Decide the best AGENT, PROFILE, COMMAND, MODE, PARALLEL, and a minimal TASK. Also produce a short REPLY.

Return STRICT JSON:
{
  "agent": "build-buddy" | "researcher" | "operator",
  "profile": "dev" | "stage" | "prod",
  "command": "verify" | "tasks" | "pr" | "reply",
  "mode": "supervised" | "auto",
  "parallel": 1,
  "task": {
    "goal": string,
    "user_story": string,
    "acceptance_criteria": [string],
    "endpoints": [string],
    "models": [string],
    "constraints": [string],
    "deliverables": [string]
  },
  "reply": string
}
Routing rubric mirrors router rules. Default to supervised/dev.
