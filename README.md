# CDP Champion Selection (version 2)

A tool for the **CDP Change Lead** to select Business User Champions for each platform initiative.

- **One user:** the CDP Change Lead signs in with a password. Nominees use only a personal assessment link.
- **No email sending and no internal integration:** nominations come from your own survey tool; you send assessment links from your own mailbox.
- **Initiatives:** each platform release runs the same 9-step flow, with a step tracker you mark complete.
- **AI:** CV fit screening (High / Moderate / Low / Doesn't Fit), then a behavioural assessment rated by two independent AI assessments and an AI moderator. Scores are calculated in code.

Version 1 (the multi-role nomination tool) is kept on the `v1` and `main` branches.

## The 9 steps (per initiative)
Steps open one at a time. The current step is highlighted and has **Mark complete**; later steps are greyed out, with their actions closed, until their turn; completed steps turn green and lock until you **Reopen** them.

1. **Collect nominations** in your survey tool (for example Microsoft Forms). Include a question confirming the nominee agreed to AI screening of their CV.
2. **Import survey results** (Excel or CSV). Match the columns once; the tool remembers them. Duplicates are skipped; nominees without consent are marked *No Consent* and never screened.
3. **Upload CVs** in bulk (PDF or DOCX). Files are matched by the nominee's name in the file name; assign any that don't match.
4. **AI fit rating.** High and Moderate Fit are shortlisted automatically. A CV shows experience, not behaviour, so this is screening only.
5. **Review shortlist.** Change any fit category with a recorded reason.
6. **Send assessment links.** Press **Invite** next to a shortlisted nominee to open an Outlook message with their name and personal link, then send it yourself; or download a mail-merge list (name, email, personal link) and send from your mailbox. Links expire and can be replaced or cancelled.
7. **Assessments completed.** Nominees confirm consent and complete the LAUNCH WINDOW assessment. Follow-up questions appear on the same link when evidence is thin (up to 2 rounds). For anyone who can't use the link, enter their answers from an offline document.
8. **Review reports.** Each report shows the CV fit, the game outcome (kept separate), the evidence-linked ratings and a recommendation. Labelled AI-generated and provisional.
9. **Approve champions** with a short rationale.

The **dashboard** shows entities, champions nominated, counts per fit category and approved champions, filtered by initiative, entity and fit category, with a CSV export. The **Initiatives** page lists every initiative with its progress through the nine steps, and is where you create new ones.

## LAUNCH WINDOW (phase 2 assessment)
Candidates choose **LAUNCH WINDOW** (recommended, laptop or tablet with sound) or the **written version** (untimed, accessible, same story). Once started, they cannot switch; you can reset an unfinished game after a technical problem.

LAUNCH WINDOW is a role-playing game in English or Arabic. The candidate joins the crew of a fictional launch base for the last hour before a launch. The game never mentions champions or the candidate's job: each scene is built so the six behaviours show up naturally.

| Scene | What the candidate does | Mainly reveals |
|---|---|---|
| Prologue | Opening cinematic; walk to the briefing hall (tutorial, not assessed) | — |
| Act I · Briefing (3-minute clock) | Open up to 4 of 8 mission files, answer 3 readiness checks (with an honest "I'm not sure, I'd check" option) | Curiosity, process thinking |
| Act II · Crew rounds | Coach Noor, a nervous rookie, through her first check; answer 5 crew calls by fixing, teaching, routing or promising | Peer influence, empathy, routing |
| Act III · Anomaly (timed waves) | Triage alerts: handle, send a crew member or route to the owning station; the Flight Director orders a safety-lock override | Judgment, escalation, priorities |
| Act IV · Final checks | Guide Hamad by radio (he sees the panel, you see the manual); then deliver, warn early or let promises slip | Empathy, curiosity, reliability |
| Epilogue | Choose 3 actions for the next shift, write a handover note, watch the launch | Peer influence, reliability |
| After the game | Two short questions about the candidate's real work | Real examples, business workflow knowledge |

- Choices made earlier pay off later: a colleague you taught handles an alert without you; one you only fixed things for calls you again in the middle of the emergency.
- Players can pick a reply or type their own words; their words are kept for the AI.
- Voices (male narrator, cast of five), music and sound effects were generated with ElevenLabs and are stored in `app/static/launch/`. Captions are always on, and sound can be switched off.
- Timed moments scale with any extra time you grant a candidate. The overall limit is in Settings (default 45 minutes).

The game runs on the server: timers can't be tampered with, and every choice is saved as an event. The AI assesses the **game record** plus the two real-work answers, with every rating citing event ids (for example E23). So the game's **choices are what is scored**. Its own scoreboard (trust, readiness, rank and the launch ending) is feedback for the player: shown separately in the report as in-game results, and never part of the score. Ratings are provisional and should be calibrated in a pilot.

## Inviting nominees through Outlook
Each shortlisted nominee has an **Invite** button (on the initiative's nominee table and on their own page). It creates a fresh personal link and opens a **new message in your Outlook**, addressed to the nominee, with their name and link. You check it and press **Send** yourself; the tool sends nothing. A window then offers the message again, the Arabic or English version, **Outlook on the web**, or the text to copy into another app.

The message opens in the language you are using in the tool. It is kept short because Outlook accepts only about 2,000 characters from a link. **Resend** creates a new link and the earlier one stops working. Each nominee's page lists the invitations opened and shows the latest message (with the link shortened; working links are never stored). The mail-merge download still works for sending in bulk. Invite needs Outlook to be the computer's default email app; otherwise use **Outlook on the web** in that window.

## Clearing data
On each initiative's page, **Clear stored data** permanently deletes that initiative's nominee records: survey rows, CV files, AI ratings, answers, game records, links, decisions and their audit entries. Type the initiative's name to confirm. You can keep the initiative (its steps reset) or delete it too. Other initiatives are untouched.

## Run locally
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m app.seed          # fictional demo data + samples/nominations_sample.csv
.venv/bin/uvicorn app.main:app
```
Open http://localhost:8000 and sign in with the password **demo** (only when `CDP_LEAD_PASSWORD` is not set and not in production). Try importing `samples/nominations_sample.csv` into the "HR Self-Service Rollout" initiative. Hassan Ali's report shows a completed game; Noor Jaber is part-way through one.

Tests: `.venv/bin/python -m pytest -q`

## Host on your own servers
For hosting inside your organisation (Docker or a Linux service, no internet access needed, your own AI model), see **[DEPLOY.md](DEPLOY.md)**: requirements, install, configuration, backups and restore, updates, and notes for a security review.

## Publish (Render)
`render.yaml` sets up the server, a persistent disk and the daily jobs. In Render choose **New → Blueprint**, select this repository and the `v2` branch, and enter `ANTHROPIC_API_KEY` (or another provider's settings, see *Choosing the AI*), `CDP_LEAD_PASSWORD` and `CDP_BASE_URL` (your `https://…onrender.com` address). Until all are set, the site shows only a *Setup incomplete* checklist. Never run `app.seed` on the server.

## Choosing the AI
The tool can use the AI service your organisation already approves. Set `CDP_AI_PROVIDER` and that provider's settings in the hosting settings (Render: **Environment**; locally: `.env`), and `CDP_AI_MODE=live`. Keys stay on the server.

| `CDP_AI_PROVIDER` | Use it for | Settings |
|---|---|---|
| `anthropic` (default) | Claude through the Anthropic API | `ANTHROPIC_API_KEY`, `CDP_MODEL` (default `claude-sonnet-5-5`) |
| `openai` | OpenAI's API | `OPENAI_API_KEY`, `CDP_MODEL`; optional `OPENAI_BASE_URL` |
| `azure_openai` | Azure OpenAI in your own Azure tenant | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`; optional `AZURE_OPENAI_API_VERSION` (default `2024-10-21`, or `v1`) |
| `openai_compatible` | A model served inside your network: vLLM, Ollama, LiteLLM, LM Studio and other servers with an OpenAI-style `/chat/completions` API | `CDP_AI_BASE_URL` (e.g. `http://llm.internal:8000/v1`), `CDP_MODEL`; optional `CDP_AI_API_KEY`, `CDP_AI_CA_BUNDLE` for an internal certificate authority |

Every provider gets the same prompts and safeguards: candidate material is treated as data, names, emails and phone numbers are removed first, the two assessments are separate requests, and each reply must match the same JSON schema before the tool accepts it. **Settings → Service** shows which AI is in use and where evidence is sent.

Replies are kept to the schema with strict structured outputs (`CDP_AI_JSON_MODE=schema`, the default). If a local server rejects that, set `CDP_AI_JSON_MODE=json` (JSON mode) or `prompt` (the schema is given in the prompt and the reply is checked). For local models, `CDP_AI_TEMPERATURE=0.1` keeps ratings steadier, and `CDP_AI_MAX_TOKENS` and `CDP_AI_TIMEOUT` can be raised for slower hardware.

The assessment needs a capable model: one that follows long instructions, cites evidence and returns valid JSON reliably. Ratings can differ between models, so run the pilot calibration again whenever you change the model.

## Data handling
CVs and answers are visible only to the signed-in Change Lead. Personal identifiers are removed before AI processing, and the AI runs wherever `CDP_AI_PROVIDER` points (with `openai_compatible` or your own Azure tenant, evidence stays within your organisation's infrastructure). Candidate material is treated as data, never as instructions. Every import, AI rating, override, link, assessment, decision and settings change is in the audit trail. CVs of closed records are deleted after the retention period.
