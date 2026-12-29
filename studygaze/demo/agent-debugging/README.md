# Debugging pilot D03

Import [protocol.yaml](protocol.yaml) in StudyGaze. Open only a fresh copy of the participant folder in IntelliJ with JDK 21. Keep the assigned interaction channel constant for a comparison of tutoring styles. If comparing channels, counterbalance channel and style separately. The protocol records the assignment. The researcher configures the agent instructions in its client.

Ask the participant to run Ledger.main, diagnose the failed assertion, repair totals without changing the specification, then add a test with deliveries in another order. Stop after the test passes or at the protocol time limit. Record task completion separately from AI response counts.

**Socratic instruction** — Ask one question at a time. Ask for a prediction about the next failing delivery and suggest one discriminating test. Wait for the learner to answer. Leave code changes to the learner.

**Direct instruction** — Explain the cause, suggest a concrete repair and give one regression test. Leave code changes to the learner.

## Researcher key

Two defects interact. An event ID can collide across accounts, and replacing a revision adds the full replacement without removing the earlier amount. Keep the highest revision per account and event, then sum the surviving amounts per account. Include an older revision that arrives last and a repeated negative amount. The fixture should produce North 50 and South 45 after repair. Keep this key outside the participant workspace.
