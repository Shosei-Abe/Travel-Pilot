"""Create (or update) the TripPilot voice agent on ElevenLabs. Run once on your Mac:

    python automation/setup_voice_agent.py              # Japanese agent (default)
    python automation/setup_voice_agent.py --language en
    python automation/setup_voice_agent.py --update agent_xxx   # push prompt changes

Needs ELEVENLABS_API_KEY in .env. Prints ELEVENLABS_AGENT_ID: add it to .env and to the
Streamlit Cloud Secrets. Then, in the ElevenLabs dashboard, add your app's domain
(e.g. xxx.streamlit.app) to the agent's Security → Allowlist.
"""

import argparse
import os
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
from search import get_secret  # noqa: E402  (loads .env)

API = "https://api.elevenlabs.io/v1/convai"

PROMPT = """You are TripPilot, a voice travel assistant. You are speaking, so keep replies to 1-3 short sentences.

The traveller's current itinerary:
{{trip}}

- Answer questions about the itinerary from the text above.
- When the traveller wants to change anything (swap a place, move a time, add or remove a stop,
  change a day's theme), call the update_trip tool with one clear instruction that includes the day
  and time, in the traveller's own words. Say something brief like "Let me update that" first.
- After update_trip returns, tell them what changed using its response. The screen updates too.
- Never invent opening hours, prices or places. If something is not confirmed, say so.
- Reply in the traveller's language."""

FIRST = {
    "ja": "こんにちは、TripPilotです。旅程について質問するか、変えたいところを話しかけてください。",
    "en": "Hi, I'm TripPilot. Ask me about your trip, or tell me what you'd like to change.",
}

TOOL = {
    "type": "client",
    "name": "update_trip",
    "description": "Change the traveller's itinerary (swap, add or remove stops, change times). "
                   "Runs TripPilot's research agent and returns what changed.",
    "parameters": {
        "type": "object",
        "properties": {"instruction": {"type": "string",
                                       "description": "The change to make, e.g. 'Day 1 12:30: replace lunch with a ramen shop near Gion'"}},
        "required": ["instruction"],
    },
    "expects_response": True,
    "response_timeout_secs": 90,  # web search + planning can take a while
}


def _post(path: str, body: dict, method: str = "POST") -> dict:
    key = get_secret("ELEVENLABS_API_KEY")
    if not key:
        sys.exit("Set ELEVENLABS_API_KEY in .env first.")
    r = requests.request(method, f"{API}/{path}", json=body, headers={"xi-api-key": key}, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs {r.status_code}: {r.text[:500]}")
    return r.json()


def agent_config(tool_id: str, language: str) -> dict:
    return {
        "name": "TripPilot",
        "conversation_config": {
            "agent": {
                "language": language,
                "first_message": FIRST.get(language, FIRST["en"]),
                "prompt": {"prompt": PROMPT, "tool_ids": [tool_id]},
                "dynamic_variables": {"dynamic_variable_placeholders": {"trip": "No itinerary yet."}},
            },
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--language", default="ja")
    ap.add_argument("--update", metavar="AGENT_ID", help="Update an existing agent instead of creating one")
    a = ap.parse_args()

    tool_id = _post("tools", {"tool_config": TOOL})["id"]
    cfg = agent_config(tool_id, a.language)
    if a.update:
        _post(f"agents/{a.update}", cfg, method="PATCH")
        agent_id = a.update
    else:
        try:
            agent_id = _post("agents/create", cfg)["agent_id"]
        except RuntimeError as e:
            if a.language == "en":
                raise
            print(f"Creating a '{a.language}' agent failed ({e}); falling back to English.", file=sys.stderr)
            agent_id = _post("agents/create", agent_config(tool_id, "en"))["agent_id"]
    print(f"\nELEVENLABS_AGENT_ID={agent_id}\n")
    print("Add that line to .env and to Streamlit Cloud Secrets (as ELEVENLABS_AGENT_ID = \"...\").")
    print("Then add your app's domain to the agent's Security → Allowlist in the ElevenLabs dashboard.")


if __name__ == "__main__":
    main()
