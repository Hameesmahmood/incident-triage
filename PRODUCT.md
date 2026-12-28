# Product

<!-- impeccable:product-schema 1 -->

Taken from the approved implementation plan ([docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md)). Lines
marked *(inferred)* were not stated there and are open to correction.

## Platform

web

## Users

- **On-call engineers**, paged when something breaks. They need to know what is failing, why, and whether to trust
  the answer. *(inferred)* Often at night on a laptop, sometimes on a phone, usually with other tools open.
- **Their team:** responders who take over, admins who manage people, tokens and spend, viewers who follow along.
- **Visitors to the hosted demo,** often engineers judging the project, who look around a read-only workspace.

## Product Purpose

Teams send logs and traces. The app opens an incident when something breaks, an AI agent investigates it with
tools, and the team gets a root cause with the evidence behind it. Success is an engineer who can check the diagnosis
in a minute and act on it, or see quickly that it is wrong.

## Positioning

Every diagnosis cites the log lines, traces and changes it rests on, and each citation opens the real record. The
agent is measured against plain rules on recorded failures, and the app shows that comparison even where the
rules do as well.

## Operating Context

- Telemetry arrives over OpenTelemetry. A sample shop that can be broken on purpose (the Lab) is connected locally.
- An investigation takes about 20 seconds and at most 20 tool calls. Its steps can be followed as they happen.
- Incidents move from open to acknowledged to resolved; people assign, comment, and mark a diagnosis right or wrong.

## Capabilities and Constraints

- Roles: viewer, responder, admin, owner. Each sees only the actions their role allows.
- Ten failure types; severities minor, major, critical; confidence low, medium, high.
- A run can end diagnosed, inconclusive or failed, and says why. Runs stop at a daily spending cap.
- React, TypeScript, Vite, plain CSS. No UI library.
- Undecided: alert channels, the audit log page and search are the next piece of work.

## Evidence on Hand

- Real investigations from the sample shop, and 60 recorded failures under [eval/recordings](eval/recordings).
- Dev set results in [eval/results](eval/results). They guided tuning, so they are not the accuracy figure. The test set has not been
  run yet.
- No customers, testimonials or production usage. Don't imply any.

## Product Principles

1. The cause comes first, and what supports it is one step away.
2. Never look surer than the run was: inconclusive, failed and low confidence are shown as plainly as success.
3. Every number shown comes from a real run, with its sample size.
4. The telemetry is untrusted text: show it, never act on it.

## Accessibility & Inclusion

*(inferred)* WCAG 2.2 AA: keyboard use throughout, contrast of at least 4.5:1, and no meaning carried by colour alone.
