# 12 — Security, Privacy, Legal & Safety Governance

**Product:** Carefity · **Status:** specification, not built yet · **Written:** 2026-11-02 against
`146cf80` · **Read first:** `00 §14`, `01 §11, §16`, `02 §4, §12`, `05 §8`, `07`.

> **This is an engineering and compliance plan, not legal advice.** Every item marked ⚖️
> must be confirmed by a qualified lawyer before launch. That review is a launch gate
> (`15` M9).

---

## WHY THIS FILE EXISTS

Carefity handles the categories of personal data that regulators protect most: health
data, body composition, photos of bodies, eating behaviour, and conversations about all of
them. It's run by a company in Jordan, for users worldwide. This file collects in one place:
- what could go wrong (the threat model);
- what data we hold and who processes it;
- which laws and store rules apply, and what each requires of us;
- the wording rules that keep us a wellness product, not a medical device;
- the governance around safety;
- the incident plan;
- the documents to produce before launch.

## WHAT PROBLEM IT SOLVES

GP2 handled privacy well (images discarded, disclaimers, deletion designed), but it was
never meant to be commercial. A paid product brings duties to consent, to transparency, to
respect data rights, to report breaches, to follow store policies and to protect safety.
Each of those has to exist in the code before launch, not be added after a complaint.

---

## 1. DECISIONS (do not re-litigate)

| # | Decision | Reason |
|---|---|---|
| L1 | **The GDPR level of protection applies to every user,** with additions for specific laws (§5). | One high standard is simpler and safer than many different ones. |
| L2 | **Health data is processed only with explicit consent** (`health_data`, at sign-up), and each sensitive feature has its **own** consent: `body_photos_store`, `images_train`, `ads_personalised`, `analytics`, and push by category (`01 §3.7`). | GDPR Art. 9(2)(a), Washington MHMDA, and Jordan's PDPL for sensitive data. |
| L3 | **Nothing is sold, and no health data is used for advertising,** ever. Ads are non-personalised (`09` G8). | Store rules (Apple 5.1.3) and MHMDA. It's also the trust position. |
| L4 | **Product analytics in the EEA, UK and Switzerland run only after the `analytics` consent** (default off). Elsewhere they're on, with an opt-out in Settings. **Health values are never sent to analytics** in any region (`08 §11`). | ePrivacy rules on accessing device storage, and minimising data. |
| L5 | **Wellness, not medicine:** no diagnosis, treatment or disease claims, enforced in copy, in the model (`05 §8`) and in the store listings (§7). | The FDA 2026 general-wellness guidance, EU MDR, UK MHRA. |
| L6 | **The AI is disclosed** at onboarding, in the chat header and in the coach's own replies (`05` C10). | EU AI Act Art. 50 and US state rules on disclosing bots. |
| L7 | **An EU representative and a UK representative are appointed** before launch ⚖️. | GDPR Art. 27 and UK GDPR Art. 27: a company outside the EU or UK offering services to people there. |
| L8 | **A data protection impact assessment is completed and signed off** before launch (§13). | GDPR Art. 35: large-scale special-category data and new technology. |
| L9 | **Safety content is reviewed by a clinician** (the pre-screen patterns, response templates, screening forms and crisis resources) before launch and every year after (§8). | `05 §8`. |
| L10 | **There's an in-app "Report this reply" on every coach message** (`02 §5.9`), feeding the safety review. | Google Play's AI-generated content policy, and good practice. |
| L11 | **Staff have no access to body photos or chat content.** Administrative access is limited to read-only metadata, logged with a reason (§9). | Least privilege. |
| L12 | **A penetration test before launch** (§12), and a vulnerability disclosure policy. | An independent check. |

---

## 2. Threat model

| Asset | Threat | Mitigation |
|---|---|---|
| Accounts | Credential stuffing, guessing | Argon2id, per-IP and per-email limits, an expiring lockout, identical responses (`02 §4.2–4.3`); Sign in with Apple/Google; new-device email (`10 §7`) |
| Sessions | Token theft | 15-minute access tokens, rotating refresh tokens with reuse detection that revokes the whole family (`01 §3.5`); refresh token in secure storage (`08` U7) |
| User data | IDOR (reading another user's records by changing an ID) | UUIDv7 IDs, every query scoped to the user, row-level security, `404` for other users' resources (`01 §16`, `02 §12.2`) |
| Body photos | Leaks, staff misuse, minors, nudity | Consent; moderation and face blurring before storage; EXIF removed; private storage with 5-minute signed URLs; no staff access path; 18+ gate (`07 §4`) |
| Health data in transit to processors | Over-sharing | A list of what each processor receives (§4); no body photos to language models (D16); no health data to ads or analytics (L3, L4) |
| The coach | Prompt injection, jailbreaks, harmful advice | Data treated as data (`05 §5`), four safety layers (`05 §8`), the evaluation gate at 100% safety (`05 §12`) |
| AI spend | Abuse that runs up costs | Quotas, per-user daily cost caps, the global budget (`05 §13.3`) |
| Entitlements | Faked purchases or ad rewards | Server-decided entitlements and RevenueCat fetches; signature-verified ad callbacks; transaction IDs used once (`09`) |
| Uploads | Malicious files, decompression bombs | Type sniffing, pixel limits, re-encoding, size limits at the proxy (`02 §11`) |
| Infrastructure | A leaked secret, a dependency compromise | Secret rotation, least-privilege keys, dependency and image scanning (`11 §10`) |
| Backups | Ransomware, account loss | An encrypted, write-once off-site copy, with the key held offline (`11` I4, §10) |

---

## 3. What data we hold

| Category | Examples | Sensitivity | Where | Kept for (`01 §11.2`) |
|---|---|---|---|---|
| Account | Email, display name, birth date, time zone | Personal | Postgres `identity` | Life of the account |
| Health and body | Weight, height, sex, InBody values, injuries, screening answers | **Special category** | Postgres `body`, `coach` | Life of the account |
| Body photos | Front, side and back images | **Special category** (images of bodies) | R2 (private) | Until the user deletes them |
| Food and training | Meals, nutrients, workouts | Health-related | Postgres `nutrition`, `training` | Life of the account |
| Coach conversations | Messages, memory facts, transcripts | Can include special-category data | Postgres `coach` | Life of the account (transcripts: 90 days after an epoch closes) |
| Recognition images | Food photos | Personal (sometimes revealing) | **Not stored**, unless the user consented to `images_train` | Until consent is withdrawn or 24 months |
| InBody sheet images | Photos of result sheets | Special category, plus identifiers on the sheet | R2 (private) | 30 days after confirmation |
| Billing | Subscription status, store IDs, prices, country | Personal | Postgres `billing` | Life of the account; provider events 13 months |
| Devices | Install ID, push token, model | Personal | Postgres `identity` | Life of the account |
| Usage and cost telemetry | AI usage per call | Pseudonymous | Postgres `ops` | 13 months, anonymised when the account is deleted |
| Product analytics | Screen views, feature use (allowlisted) | Pseudonymous, no health data | PostHog (US) | PostHog's retention setting: 12 months |
| Errors | Stack traces, request IDs | Pseudonymous | Sentry | 90 days |

---

## 4. Processors and sub-processors (published in the privacy policy, with DPAs on file)

| Processor | Purpose | Data received | Region | Transfer safeguard ⚖️ |
|---|---|---|---|---|
| Render | Hosting, database | Everything stored | US (Virginia) | DPA + standard contractual clauses |
| Cloudflare | DNS, TLS, WAF, R2 storage | Traffic metadata; stored objects (encrypted) | Global edge; R2 storage location hint for eastern North America | DPA + SCCs |
| Anthropic | Coach, food fallback, InBody extraction, summaries, reviews | Chat, context snapshot, food photos (when the fallback runs), InBody images | US | Commercial terms + DPA. API inputs aren't used for training by default. Retention as in Anthropic's commercial terms (recorded at signing). |
| AWS | Photo moderation (Rekognition); off-site backups (S3) | Body photos for the length of the moderation call; encrypted database dumps | us-east-1 / us-west-2 | DPA + SCCs, with the AI services opt-out (`11` I5) |
| RevenueCat | Subscription management | User UUID, purchases, store receipts | US | DPA + SCCs |
| Apple, Google | App stores, billing, sign-in | Purchases, sign-in identity | Global | Their terms |
| Google AdMob | Rewarded ads | Device and ad-interaction data (non-personalised) | Global | Google's ads terms + consent tool. **No health data.** |
| Expo | Push delivery | Push tokens, notification text (no health numbers, `10` N5) | US | Expo's terms + DPA |
| Resend | Transactional email | Email address, email content (no health data) | US | DPA + SCCs |
| Sentry | Error tracking | Pseudonymous errors, bodies removed | US | DPA + SCCs |
| PostHog | Product analytics | Pseudonymous allowlisted events | US | DPA + SCCs |
| Better Stack | Logs and uptime | Structured logs, no bodies | EU/US (choose EU if available) | DPA + SCCs |
| Open Food Facts | Data source only (download) | Nothing about users | — | — |

**Any new processor** needs an update to this table, the privacy policy and the data
protection impact assessment **before** it receives any data.

---

## 5. Laws and what they require of us ⚖️

### 5.1 Jordan: Personal Data Protection Law No. 24 of 2023 (in force since 17 March 2024)

The home jurisdiction of the company.
- **Consent:** lawful, specific and clear purposes; explicit consent for sensitive data,
  which covers our health data. Our consent flow does this (L2).
- **Data subject rights:** access, correction, deletion and objection, covered by the
  in-app tools and the support process (§9).
- **Transfers abroad:** the law restricts transfers to recipients with a lower level of
  protection than Jordan's. We use processors abroad (§4), so ⚖️ **the lawyer must confirm
  the transfer mechanism** (contractual safeguards, consent wording, or anything the
  regulations under the law require), and **any registration duty or need for a data
  protection officer.**
- **Breaches:** ⚖️ the lawyer confirms the notification duties and timelines under the
  law and its regulations. Until then, the strictest timeline in §11 applies.

### 5.2 EU GDPR and UK GDPR (they apply because we offer the service to people there, Art. 3(2))

**Legal bases:**

| Processing | Basis |
|---|---|
| The account and the service | Contract, Art. 6(1)(b) |
| **Health data** | **Explicit consent, Art. 9(2)(a)** |
| Security and fraud prevention | Legitimate interest, with a written balancing assessment |
| Ads and analytics | Consent where ePrivacy requires it (L4) |

**What has to exist:**
- **Representatives:** an EU and a UK representative (L7).
- **Records of processing** (Art. 30).
- **A data protection impact assessment** (Art. 35, L8).
- **Data protection by design:** the whole design of `01`.
- **Rights:** access and portability (the export, `02 §5.2`), erasure (deletion), and
  withdrawing consent (`02 §5.2`), all answered within **one month**.
- **Breach notification** to the supervisory authority within **72 hours**, and to users
  without undue delay when the risk is high (§11).
- **Transfers:** standard contractual clauses (or the EU–US Data Privacy Framework, where a
  processor is certified) for every US processor.

### 5.3 United States

- **There's no comprehensive federal privacy law.** The FTC Act prohibits unfair or
  deceptive practices, so **every privacy statement must be true.**
- **FTC Health Breach Notification Rule:** health apps that aren't covered by HIPAA must
  notify affected users, the FTC (and, in some cases, the media) after a breach of
  identifiable health information, which includes unauthorised disclosures. **Notify within
  60 days** (§11).
- **HIPAA doesn't apply** (we're not a covered entity or business associate). **We never
  claim "HIPAA compliant".**
- **Washington My Health My Data Act** (and similar laws, such as Nevada's):
  - consent to collect consumer health data, and **separate** consent to share it;
  - a **Consumer Health Data Privacy Policy** with a prominent link on the website;
  - no selling without a signed authorisation;
  - deletion rights.

  Our design meets these (L2, L3). The separate policy is produced as part of §13.
- **State comprehensive privacy laws** (California, Colorado, Connecticut, and others)
  apply above size thresholds. **Monitor the thresholds** (`13`), and the GDPR baseline
  covers most duties.
- **Auto-renewing subscriptions** (state rules such as California's): clear terms before
  purchase, and an easy way to cancel. Store billing and our paywall copy cover this
  (`08 §5`).

### 5.4 AI rules

- **EU AI Act:** Art. 50 transparency (people must be told they're interacting with an AI)
  applies to the coach (L6). The coach isn't a high-risk system under the Act's annexes as
  a wellness coach. ⚖️ The lawyer confirms there's no medical-device link that would make
  it high-risk.
- **US state rules on disclosing bots:** the same disclosure satisfies them.

### 5.5 Medical-device rules

- **US FDA:** the January 2026 general-wellness guidance doesn't treat low-risk,
  non-invasive products that support a healthy lifestyle and make no diagnosis or
  treatment claims as devices.
- **EU MDR and UK rules:** software with a medical purpose is a device. Ours has none.
- **This depends on how we describe the product** (§7) and on the coach's medical-scope
  rules (`05 §8`).

### 5.6 Other licences and permissions ⚖️

| Item | Question for the lawyer |
|---|---|
| Open Food Facts | The ODbL obligations of our use (`03 §7.1`) |
| PAR-Q+ | The terms of use for embedding it unchanged in an app (`05 §9`) |
| The eating-disorder screen | The licensing of its SCOFF-based wording (`05 §9`) |
| "InBody" | That mentioning it to describe compatibility ("reads your InBody results") is allowed without implying endorsement. No InBody logos. |
| The app name | A trademark clearance search before the name is chosen (`00 §17` Q1) |
| Food-101 | The risk position on the model trained on it, until it's retired (`03 §10.4`) |
| **Code from the graduation project** | Two points. (1) The GP2 partner wrote parts of the mobile app (9 commits: login/register, home, history, profile, insights, hooks, the API layer), and probably holds copyright in them. Our position (changed 2026-11-02, `15` S1b): the owner carries those files over, and M4 redesigns the mobile UI/UX from `08`. **The copyright question stays open** until she signs a written assignment or licence, or her code has been replaced. The lawyer reviews it before launch (M9). (2) **Check the university's intellectual-property rules for graduation projects** before commercialising. Some universities claim rights or require approval. |

---

## 6. App store compliance (checked against the current guidelines at submission)

**Apple:**
- **1.4.1 (health):** accuracy disclosures; "consult a doctor" wording on health screens.
- **3.1.1 and 3.1.2:** in-app purchase for digital subscriptions, and the full terms.
- **4.8:** Sign in with Apple offered, because Google sign-in is offered.
- **5.1.1:** a privacy policy; data collection only with consent; account deletion in the
  app (and Sign in with Apple token revocation).
- **5.1.2:** no data used for tracking.
- **5.1.3:** health and HealthKit data never used for ads or marketing, and never stored in
  iCloud.
- **The privacy manifest and App Privacy labels:** every data type in §3, plus each SDK's
  own disclosures (RevenueCat, AdMob, Sentry, PostHog, Expo).
- **App Review notes** (`08 §15`).

**Google Play:**
- **The User Data policy and the Data safety form**, consistent with §3 and §4.
- **The Health apps declaration.**
- **Account deletion,** both in the app and through a web link.
- **Permissions:** photo access through the photo picker (or a justified permission);
  camera.
- **The AI-generated content policy:** users can report or flag AI output inside the app
  (L10), and we take steps against generating restricted content (`05 §8`).
- **The ads policy:** rewarded ads clearly labelled and opt-in.
- **The subscriptions policy:** clear terms and cancellation instructions.
- **Target API level.**

---

## 7. Wording and claims policy (store listings, app copy, marketing, coach)

| Allowed | Never |
|---|---|
| "Personal training and nutrition guidance" | "Treats", "cures", "diagnoses", "prevents" anything |
| "Estimates portions; you can adjust them" | "Accurate to the gram", "clinically proven" (unless we have the evidence on file) |
| "LiDAR-enhanced accuracy" **only after `04 §7` passes**, linked to the evidence report | Any accuracy claim without its evidence report |
| "Reads your InBody results" | Implying InBody endorses us, or using their logos |
| "AI coach", "your coach is an AI" | "Certified trainer", "nutritionist", "dietitian", "doctor" for the AI |
| "Designed with a certified coach" (once `06` E3 is true, naming their certification) | Using a credential that isn't backed by a reviewed template set |
| Progress over time ("waist estimate −3 cm since week 0") | Body judgements ("fat", "obese", "ideal body"); before/after marketing photos without written consent and model releases |
| "Not medical advice. Check with a doctor before starting a new exercise programme, especially if you have a health condition." (onboarding, the PAR-Q+ screen, the InBody screen) | Hiding disclaimers in the terms |

**The disclaimer text is served by the API**, as GP2 did (`HANDOFF.md` "one rule that isn't
stylistic"), so the app and the server can never disagree.

---

## 8. Safety governance

- **Clinician review** (L9): a licensed clinician with eating-disorder and crisis
  experience reviews `content/safety/*`, the screening forms and the crisis resources.
  Their name, credentials and the date are recorded in `content/safety/REVIEW.md`. **Before
  launch and every year after, and after any change to those files.**
- **Weekly safety review** (the owner, 30 minutes):
  - open `coach.safety_event` rows;
  - flags from the asynchronous review (`05 §8.5`);
  - "Report this reply" items (L10);
  - output-guard triggers.

  Each item is marked as a correct catch, a false positive or a **miss**. **Every miss
  becomes an evaluation scenario within a week** (`05 §12`).
- **Checking the crisis resources:** every quarter, confirm the helpline links and phone
  numbers are still valid.
- **A safety failure that reached a user** (harmful advice that wasn't caught) is a
  **SEV2**:
  1. stop it from happening again (the output guard, then the prompt);
  2. add evaluation scenarios;
  3. write a post-incident note;
  4. if harm may have occurred, assess whether to contact the user, with the lawyer.

---

## 9. Internal access and data requests

- **No admin interface in P1.**
- **Production access** goes only through `scripts/admin_session.py` (`11 §10`):
  1. state a reason;
  2. an `ops.audit_log` entry is written;
  3. a session opens with `app_readonly`, which can't read `coach.message`, the body
     tables, screening answers or provider payloads (`01 §16.1`).
- **Body photos have no access path for staff at all** (L11).
- **Data subject requests sent by email** (access, deletion, correction):
  - verified by asking the user to confirm from inside the signed-in app (a support code
    shown in Settings);
  - fulfilled with the same export and deletion tools;
  - answered within **30 days**, logged in `ops.audit_log`.

---

## 10. Ethics and wellbeing

- **No body scoring or rating, no "ideal body" comparisons,** and no before/after content in
  the app (`07` B9).
- **Eating-disorder safeguards:** the screening (`05 §9`), the restrictions (`06 §3.5`),
  the output guard, and **no ads for weight-loss products** (`09` G9).
- **No pressure from streaks.** Streaks celebrate, and missing a day never triggers a
  shaming message. Notifications stay restrained (`10`).
- **Inclusive language:** examples and imagery across body types, ages and abilities.
  The coach's default style is neutral about gender.
- **Privacy on the device:** when the app goes to the background on the check-in, InBody or
  coach screens, the app-switcher snapshot is **blurred**, because those screens can show
  sensitive content.

---

## 11. Incident response

1. **Detect:** alerts (`11 §7`), user reports, the safety review, security reports.
2. **Assess the severity** (`11 §8`). **Any confirmed or suspected exposure of personal
   data is a SEV1.**
3. **Contain:** revoke keys and sessions, block the path, preserve the evidence (logs,
   snapshots).
4. **Judge the breach:** what data, how many users, which jurisdictions, and the risk to
   people.
5. **Notify** ⚖️, starting the clock at the moment we become aware:

   | Who | When |
   |---|---|
   | EU/UK supervisory authorities, through the representatives and the lawyer | **72 hours** |
   | Affected users, if the risk is high | Without undue delay |
   | FTC and affected users (US health breach rule) | Within **60 days** |
   | Jordan, as the law and its regulations require | (lawyer to confirm) |

   Templates are prepared in advance in `ops/incident/`.
6. **Post-incident note within 7 days:** timeline, root cause, fixes, and the actions to
   prevent it from happening again.

---

## 12. Security controls checklist (tracked in `ops/security-checklist.md`)

- **Authentication and sessions:** `02 §4` (Argon2id, rotation, reuse detection, the
  reauth token, the expiring lockout).
- **Access control:** composite keys, row-level security and query scoping (`01 §2.3`,
  §16); `404` for resources that aren't the user's.
- **Input validation:** strict Pydantic (`extra = forbid`) and length and range limits;
  upload sniffing and re-encoding (`02 §11`).
- **Cryptography:**
  - TLS 1.2+ everywhere, with HSTS;
  - Argon2id for passwords;
  - SHA-256 hashes for tokens;
  - AES-256-GCM for Apple refresh tokens (`02 §4.6`);
  - provider encryption at rest for Postgres and R2;
  - `age` encryption for the off-site dumps.
- **Logging:** no bodies for sensitive routes, Sentry scrubbing, request IDs, audit logs
  for administrative actions.
- **Mobile** (OWASP MASVS, selected controls):
  - secure storage for the refresh token;
  - no secrets in the app bundle;
  - no sensitive data in logs;
  - snapshot blurring (§10);
  - certificate pinning **not** used (rotating certificates would break the app).
- **Dependencies and images:** scanning in CI (`11 §5.1`).
- **Penetration test** (L12): an external test before launch, covering authentication and
  sessions, IDOR across every resource, the upload pipelines, the webhooks (signatures,
  replay), entitlement bypass, rate limits, and prompt injection through user content.
  Budget: obtain 2 quotes ⚖️.
- **Vulnerability disclosure:** `/.well-known/security.txt` on the website, a
  `security@` email address, acknowledgement within 72 hours, no legal action against good
  faith research.

---

## 13. Documents to produce before launch (owner + lawyer, `15` M9)

1. Privacy policy (covering §3, §4, §5, rights, retention, and backups kept 30 days)
2. Consumer Health Data Privacy Policy (MHMDA), linked from the website footer
3. Terms of service, including the subscription terms, the wellness and medical
   disclaimer, the AI disclosure, acceptable use, and governing law ⚖️
4. Consent texts, one for each purpose in `01 §3.7`, versioned (`document_version`)
5. Records of processing (GDPR Art. 30)
6. Data protection impact assessment (the risks in §2 and §10 with their mitigations), with
   sign-off
7. Legitimate interest assessment (security and fraud)
8. Signed data processing agreements with every processor in §4, plus the transfer
   safeguards
9. EU and UK representative agreements (L7)
10. The incident response plan and notification templates (§11)
11. The retention schedule (`01 §11.2`), published in a short form in the privacy policy
12. A record of the lawyer's review (`ops/legal-review.md`): the date, the scope, the open
    items

---

## Questions for the lawyer (must be answered before launch)

1. Jordan PDPL: the mechanism for transfers abroad, any registration duty, the need for a
   data protection officer, and breach-notification timelines.
2. The choice of EU and UK representatives, and which supervisory authority leads.
3. Governing law, and how consumer protection in the EU and the US interacts with it.
4. The ODbL, PAR-Q+, SCOFF-based screen, InBody and Food-101 items in §5.6.
5. Whether anything in the coach's scope, including the safety pause, could be seen as a
   medical purpose under the EU MDR.
6. Whether the consent wording for `images_train` makes clear that models already trained
   aren't recalled when consent is withdrawn (stored images *are* deleted).

## DISCUSSION / DEFENSE QUESTIONS

**Q: "Why apply GDPR to everyone, even users in the US?"**
A: Because the strictest regime that applies to us forces the right engineering anyway
(consents, rights, minimisation, deletion). Running two sets of rules would create bugs in
exactly the places where mistakes are expensive (L1).

**Q: "Why can't staff look at body photos, even for support?"**
A: There's no support case that needs it, and every access path is a risk. If a user has
a problem with a photo, they can delete it themselves (L11).

**Q: "Is sending chats to Anthropic compatible with 'we don't share your health data'?"**
A: Anthropic is a *processor* acting on our instructions under a DPA, not a third party we
share with for its own purposes. The privacy policy names it and explains why, and the
consent text covers processing by our service providers (§4).

**Q: "Why a clinician, if the coach isn't medical?"**
A: The coach won't diagnose, but it will meet people in crisis and people with disordered
eating. The words it uses in those moments must be right, and that's a clinical question,
not an engineering one (L9).

## COMMON MISTAKES

- **Claiming "HIPAA compliant"** (§5.3).
- **Starting analytics before consent in the EEA/UK** (L4).
- **Adding an SDK or processor without updating §4,** the privacy labels and the impact
  assessment.
- **Letting marketing use before/after photos, or accuracy claims, without evidence on
  file** (§7).
- **Treating a safety miss as a bug fix only,** with no evaluation scenario added (§8).
- **Waiting to "be sure" before starting the breach clock** (§11).
- **Copying the PAR-Q+ wording into a modified form** (§5.6).
