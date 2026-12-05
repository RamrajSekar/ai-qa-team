# Phase 1 — Test Design MVP release gates

Current delivery priority: finish Test Design before advancing the Execution MVP.
The separate manual-testing slice is described in
[MANUAL_TEST_EXECUTION](MANUAL_TEST_EXECUTION.md): selected approved case versions,
Release/Cycle manifests and human-reported results. It does not qualify automated
execution or close recording-ingestion and real-provider release gates.
The existing execution implementations, flags, data and histories remain preserved.
No product readiness claim follows from a synthetic browser or mocked API check.

## Before onboarding real users — decision recorded 2026-12-01

1. Run the end-to-end Test Design pilot on the current Production setup with a
   dedicated test account and synthetic data. Export the approved cases and pilot
   evidence worth keeping. Keep any pilot checkout in Stripe test mode.
2. Before onboarding real users, switch Production to fresh MongoDB and Redis.
   Start with empty stores and keep the pilot data in the old database for the
   rollback window. Back it up before the switch and reconcile any open Stripe
   test subscriptions in Stripe.
3. On the fresh setup, bootstrap and verify the platform owner, initialize Managed
   AI spend control with the reviewed opening balance for the billing period, and
   deploy the Production API with the new connections.
4. Before inviting real users, confirm fresh sign-in, project creation, one Managed
   AI request, and usage recorded in the new database. If test checkout is enabled,
   verify that a test webhook updates the correct account in the new database.

The pilot and the post-cutover smoke test are separate launch checkpoints. Track
the remaining Test Design release gates below.

| Capability | Current state and release gate |
| --- | --- |
| Project onboarding | Existing account/project setup; refreshed UI. Real development login/manual journey still required. |
| Product learning | Document/timestamped-transcript sources and reviewed snapshots exist. This is durable project memory, not LLM fine-tuning. |
| Narrated recording intake | NOT IMPLEMENTED. Private storage is not available; upload/transcription/media handling and deletion/security tests remain required for the original scope. |
| Knowledge governance | Human approval, expected/observed/inferred/unknown separation and successors exist. Multi-host approval-head coordination remains unqualified. |
| Story analysis | M3 adds explicitly labelled story-only review without mandatory acceptance criteria; approved knowledge adds conflict checks. Shared stale-context and generation gates remain. See QA_AGENT_STORY_M3.md; real supported-model checks remain. |
| Ask | M4 adds default-off current-approved-context answers with validated citations and metering. See KNOWLEDGE_SECURITY_ASK_M4.md; live provider/data-quality verification remains. |
| Knowledge encryption | Disabled KMS/envelope preparation only. Encrypted Mongo storage, all-copy migration, managed identity/key provisioning and live qualification are NOT delivered; confidential-customer activation remains gated. |
| Scenarios | Knowledge-aware coverage intents describe WHAT; legacy records remain readable. Requested/allowed/actual counts exposed. |
| Detailed testcase design | NLP instructions, explicit expectations/assertions, data and rule/criterion links exist. Human review is required. |
| Review/export | Immutable NLP drafts and per-case CAS approval, manual-use text/JSON exports; source changes require review. No automation begins. |
| Prompt governance | Platform OWNER/ADMIN only, configured via backend owner bootstrap. Phase 2 legacy migration is implemented; synthetic draft model preview and normal-login qualification remain. |
| Usage and limits | Existing credits/rate limits retained. Not a proven dollar budget; concurrent generation quota safety remains unqualified. |
| Pilot qualification | Real user journey, representative design-quality review, privacy/isolation, retention and recording ingestion gates remain open. |

Manual journey: sign in → project → Product Knowledge → reviewed/approved knowledge
→ story/acceptance criteria → analyze and resolve blockers → request distinct scenario
coverage → approve scenario → generate detailed cases → review/save/approve NLP design
→ export for manual use. Teach-back remains optional planned work. Avoid customer
credentials or personal data in training/design content.

See [PRODUCT_KNOWLEDGE](PRODUCT_KNOWLEDGE.md), [PLATFORM_PROMPTS](PLATFORM_PROMPTS.md)
and [UI_UX_REFRESH](UI_UX_REFRESH.md) for actual checks and limits. Phase 2 execution
architecture is planned in [HYBRID_EXECUTION_PLAN](HYBRID_EXECUTION_PLAN.md); it is not
implicitly authorized by Test Design completion work.


## 2026-11-20 qualification checkpoint

See [Test Design qualification](TEST_DESIGN_QUALIFICATION.md). The committed API
passed the authenticated signup → knowledge → story analysis → scenario → reviewed
case → export journey against a separate local Mongo replica set with deterministic
AI responses. Tenant/role checks and single-winner approval/AI-credit reservations
passed. **Concurrent scenario/test-case last-slot enforcement failed**: both requests
saved records beyond the shared limit. Phase 1 sign-off remains blocked until atomic
resource reservations/settlement are implemented and reverified. These local checks
do not close real-provider quality, Redis distribution or multi-host failover gates.
Audio/video remains deferred by the user's scope decision; unfinished ingestion is
not activated by qualification.


## 2026-11-21 development checkpoint

Scenario/test-case last-slot races are fixed in development with transactional reservations. See [resource quota checkpoint](RESOURCE_QUOTA.md) for evidence, old-writer cutover and remaining gates.
