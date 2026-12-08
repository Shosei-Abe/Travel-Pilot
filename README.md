<p align="center"><img src="assets/logo.png" width="96" alt="TripPilot compass logo"></p>

# TripPilot

**Itineraries drawn from real sources, every stop accounted for.**

TripPilot is an AI travel agent. Give it a destination, number of days, budget and interests: it searches
the live web, plans the days with Claude, and checks every citation in code, so you always know which
stops, prices and opening hours are backed by a source. You can then refine the plan by chat, by voice
or by hand, take it with you as a PDF, and save every stop to Google Maps.

`Search → Reason → Plan → Verify`

Built at a two-hour AI hackathon (Tavily × Anthropic), then extended into a tool for real trips.

---

## Features

| | |
|---|---|
| **Live research** | Tavily runs 4–5 searches in parallel (sights, food, official hours and fees, transport). Social media is excluded. |
| **Official sources first** | Government, city and tourism-board sites and venues' own sites are tagged `[OFFICIAL]`, ranked first and preferred by Claude for hours and prices. After planning, TripPilot looks up an official page for every stop that lacks one and shows it as **◆ Official**. |
| **Verified citations** | Every URL Claude cites is matched against what was actually retrieved; anything else is removed and the stop is marked **Unverified**. Prices are labelled *from source* or *≈ estimate*. |
| **Robust to model output** | Claude returns the plan through a `submit_itinerary` tool; the result is normalised (stringified fields, "¥1,500"-style numbers, missing parts) before it is used, so odd output never crashes the app. |
| **Refine by chat** | "Swap the Day 1 lunch for a ramen place" — the agent searches again if needed, changes only that stop and re-verifies. Japanese works too. |
| **Voice agent** | Talk to TripPilot (ElevenLabs). Ask about the trip or say what to change; the same Claude edit agent updates the plan and the agent tells you what changed. |
| **Edit by hand** | Per-day table: start / end time, place, category, cost, note; add or remove stops. A place you type yourself is marked unverified until the agent finds a source for it. |
| **Map** | Every stop on an in-app map, coloured by category, numbered in visiting order, with each day's route. |
| **PDF** | *Download plan · PDF*: an A4 itinerary with clickable sources, readable on any phone (Japanese font embedded). |
| **Google Maps** | A Google Maps link on every stop, a CSV export for Google My Maps, and *(experimental)* automatic My Maps creation on your Mac — triggered from your phone. |
| **Honest fallback** | If an API fails, a sample plan is shown with a clear **DEMO DATA** banner, never a silent fake. |

## How it works

```
             ┌──────────── Streamlit app (Streamlit Cloud or your Mac) ────────────┐
 traveller → │ form → Tavily search → Claude (tool use) → normalise → verify URLs  │ → itinerary, map, PDF
             │          ▲                    ▲                                      │
             │   official-page lookup    chat / voice edits (search_web tool)     │
             └──────────────────────────────┬──────────────────────────────────────┘
                                            │ "Send to Google Maps via my Mac"
                                            ▼
                         Supabase table mymaps_jobs  ◄──►  worker on your Mac
                                                           └─ Playwright drives your signed-in
                                                              Chrome → Google My Maps
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # add your keys
streamlit run app.py
```

Check each stage on its own: `python search.py` (Tavily only) and `python agent.py` (full pipeline, prints JSON).

### Configuration

Keys go in `.env` locally and in **Secrets** on Streamlit Cloud.

| Name | Required | Used for |
|---|---|---|
| `ANTHROPIC_API_KEY` | yes | Planning and edits (Claude) |
| `TAVILY_API_KEY` | yes | Web search |
| `CLAUDE_MODEL` | no | Override the model (default `claude-sonnet-5-5`) |
| `GOOGLE_MAPS_API_KEY` | no | Better geocoding for the map (otherwise OpenStreetMap, about 1 stop per second) |
| `ELEVENLABS_AGENT_ID` | for voice | Agent created by `automation/setup_voice_agent.py` |
| `ELEVENLABS_API_KEY` | Mac only | Only to create or update the voice agent |
| `SUPABASE_URL`, `SUPABASE_SECRET_KEY` | for phone → Mac | Job queue. Use the project's **secret** key (`sb_secret_…`), not the publishable/anon key |

## Deploy (Streamlit Cloud)

1. Push the repo to GitHub and create an app on [share.streamlit.io](https://share.streamlit.io) with main file `app.py`.
2. **⋮ → Settings → Secrets**: TOML with quoted values, for example `TAVILY_API_KEY = "tvly-..."`.
   To copy them from `.env` without typos (macOS):
   ```bash
   python -c "
   from dotenv import dotenv_values
   v = dotenv_values('.env')
   keys = ['ANTHROPIC_API_KEY','TAVILY_API_KEY','SUPABASE_URL','SUPABASE_SECRET_KEY','ELEVENLABS_AGENT_ID','GOOGLE_MAPS_API_KEY','CLAUDE_MODEL']
   print('\n'.join(f'{k} = \"{v[k].strip()}\"' for k in keys if v.get(k)))" | pbcopy
   ```
3. **⋮ → Reboot app** after changing Secrets.

Pushing to `main` redeploys automatically.

## Voice agent (ElevenLabs)

```bash
python automation/setup_voice_agent.py      # prints ELEVENLABS_AGENT_ID=agent_...
```

Put the ID in `.env` and Secrets, and add your app's domains (`localhost`, `xxx.streamlit.app`) to the
agent's **Security → Allowlist** in the ElevenLabs dashboard if you use an allowlist. A *Talk to TripPilot*
button appears once a plan exists. The agent gets the current itinerary as context; its `update_trip`
client tool runs the Claude edit agent and returns what changed (up to 90 s).

## Save to Google Maps from your phone

Google offers no API for writing to Google Maps or My Maps, so TripPilot drives **your own signed-in
Chrome on your Mac**. The phone only queues the job.

1. `SUPABASE_URL` and `SUPABASE_SECRET_KEY` in `.env` (Mac) and in Secrets (app).
2. On the Mac:
   ```bash
   pip install -r requirements-local.txt
   playwright install chromium
   python automation/mymaps_sync.py login          # sign in to Google once in the window that opens
   python automation/mymaps_worker.py --install    # start the worker at every login
   ```
3. Keep the Mac awake and logged in. The app shows **● Your Mac is online** when the worker is running.

The worker checks in every 10 seconds. Jobs wait while the Mac is offline; a job stuck for 15 minutes is
marked failed so you can resend. Log: `~/.trippilot/worker.log`.

Without the phone flow, run the app on the Mac with `TRIPPILOT_LOCAL_AUTOMATION=1 streamlit run app.py`
for a direct *Send to Google My Maps · this Mac* button, or use the CLI:
`python automation/mymaps_sync.py import trippilot_mymaps.csv --title "Kyoto"`.

### What the automation does, and its safety rules

Creates a **new** map → names it → imports the CSV (Address for location, Name for titles) → groups
places by Category → checks every stop was placed and the map was saved. The map then appears in the
Google Maps app under **Saved → Maps**.

- It never handles your Google password; you sign in yourself once, in a separate Chrome profile
  (`~/.trippilot/chrome-profile`).
- It only works in a map it has just created and proven empty (an empty *Untitled layer* with a visible
  *Import* link). If it cannot prove that, it stops without changing anything, so your existing maps
  are never touched.
- It works with the English and Japanese My Maps interface, and saves a screenshot of every step in
  `~/.trippilot/logs/<time>/`; a failure message names the step, what was on screen and the screenshot.

> **Status (Dec 2026): experimental.** Sign-in, import and the phone → Mac queue work. Creating a new map
> currently fails in our tests even with a manual click on *Create a new map*, which points to a My Maps
> or browser-side issue under investigation. Until then, use the CSV export (below).

### Manual fallback: CSV → Google My Maps

*Export to Google My Maps · CSV*, then on [mymaps.google.com](https://www.google.com/maps/d/):
Create a new map → Import → location column **Address**, title column **Name** → *Uniform style* →
group by **Category**.

### As an MCP server (Claude Desktop / Claude Code)

```bash
claude mcp add trippilot-mymaps -- "$PWD/.venv/bin/python" "$PWD/automation/mcp_server.py"
```

Tools: `mymaps_check_login`, `mymaps_login`, `send_csv_to_mymaps`, `send_plan_to_mymaps`.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| **DEMO DATA** banner | The line below it names the failing API. Usually a missing or mistyped key. |
| `Supabase 401: Invalid API key` | The key belongs to another Supabase project, or it is the publishable/anon key. Use this project's secret key. |
| `Supabase 404 … Could not find the table` | `SUPABASE_URL` points to another project. |
| Supabase unreachable after a quiet week | Free-tier projects pause after about 7 days without traffic. Restore it in the dashboard; a running worker keeps it awake. |
| No *Talk to TripPilot* button | `ELEVENLABS_AGENT_ID` is wrong (the widget fetches `agent_not_found`) or the domain is not in the agent's allowlist. |
| `Not signed in to Google` | Run `python automation/mymaps_sync.py login`. |
| macOS "python3.11 was prevented from modifying apps" | System Settings → Privacy & Security → App Management → allow your terminal. |
| Worker can't read the project | macOS limits background access to `~/Downloads`; keep the project in e.g. `~/dev`. |

## Project layout

| File | Role |
|---|---|
| `app.py` | Streamlit UI: form, itinerary, map, chat and voice, editing, exports, send to Mac |
| `agent.py` | Pipeline (search → plan → normalise → official pages → verify), chat edit agent, CSV export |
| `search.py` | Tavily queries, official-source detection and lookup, secrets |
| `prompts.py` | Claude prompts and tool schemas (`submit_itinerary`, `search_web`) |
| `editing.py` | Manual per-day edits |
| `geo.py`, `map_view.py` | Geocoding and the pydeck map |
| `pdf_export.py` | PDF itinerary |
| `voice.py` | ElevenLabs widget bridge (client tool → Claude edit agent → spoken reply) |
| `jobs.py` | Supabase job queue shared by the app and the Mac worker |
| `automation/` | My Maps automation, Mac worker, MCP server, voice-agent setup |
| `assets/` | Logo and the embedded IPA Gothic font |
| `sample_data/` | Labelled demo plan used when an API fails |

## Security

- Keys live only in `.env` (git-ignored) and Streamlit Secrets — never in code. Before committing, run
  `git status` and make sure no key or `.env` is staged.
- The Supabase tables have row-level security on and no public policies; only the secret key, used
  server-side by the app and the worker, can read them.
- The Google session for the automation stays on your Mac in `~/.trippilot/`.

## Credits

Map data © OpenStreetMap contributors, © CARTO. PDF font: IPA P Gothic (IPA Font License, see
`assets/fonts/`). Powered by Tavily, Anthropic Claude, ElevenLabs and Supabase.
