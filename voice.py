"""ElevenLabs voice agent inside Streamlit.

The ElevenLabs widget runs in the page. When the agent calls its `update_trip` client tool,
the JS below sends the instruction to Python (a trigger value), Python runs TripPilot's Claude
edit agent, and the reply comes back through `data`, which resolves the tool call so the
agent can say what changed.
"""

import os

import streamlit as st

from editing import end_time
from search import get_secret

WIDGET_SCRIPT = os.getenv("TRIPPILOT_CONVAI_SCRIPT", "https://unpkg.com/@elevenlabs/convai-widget-embed")

JS = r"""
export default function (component) {
  const { data, parentElement, setTriggerValue } = component;
  const S = (window.__tpVoice = window.__tpVoice || { pending: {}, widget: null });

  // A reply from Python resolves the matching update_trip call.
  if (data.reply && S.pending[data.reply.id]) {
    S.pending[data.reply.id](data.reply.text);
    delete S.pending[data.reply.id];
  }

  // Create the widget once and keep it across reruns so an ongoing call is not cut off.
  if (!S.widget || !S.widget.isConnected) {
    const w = document.createElement("elevenlabs-convai");
    w.setAttribute("agent-id", data.agent_id);
    w.setAttribute("variant", "compact");
    w.setAttribute("action-text", "Talk to TripPilot");
    w.setAttribute("avatar-orb-color-1", "#1c1b19");
    w.setAttribute("avatar-orb-color-2", "#8a4b14");
    w.addEventListener("elevenlabs-convai:call", (event) => {
      event.detail.config.clientTools = {
        update_trip: ({ instruction }) =>
          new Promise((resolve) => {
            const id = Date.now() + "-" + Math.random().toString(36).slice(2);
            S.pending[id] = resolve;
            setTriggerValue("request", { id, instruction });
            setTimeout(() => {
              if (S.pending[id]) {
                delete S.pending[id];
                resolve("Still working on it. The itinerary on screen will update in a moment.");
              }
            }, 85000);
          }),
      };
    });
    document.body.appendChild(w); // outside Streamlit's element tree, so reruns never remove it
    S.widget = w;
  }
  // Context for the next conversation the traveller starts.
  S.widget.setAttribute("dynamic-variables", JSON.stringify({ trip: data.trip }));

  if (!document.querySelector("script[data-tp-convai]")) {
    const s = document.createElement("script");
    s.src = data.script;
    s.async = true;
    s.type = "text/javascript";
    s.dataset.tpConvai = "1";
    document.head.appendChild(s);
  }
}
"""

_component = None


def _voice_component():
    global _component
    if _component is None:
        _component = st.components.v2.component("trippilot_voice", js=JS, isolate_styles=False)
    return _component


def trip_summary(plan: dict, limit: int = 3500) -> str:
    """Compact text of the itinerary for the voice agent's prompt."""
    lines = [f"Destination: {plan.get('destination', '')}. {plan.get('summary', '')}"]
    for d in plan.get("days", []):
        lines.append(f"Day {d.get('day')}" + (f" ({d['theme']})" if d.get("theme") else "") + ":")
        for a in d.get("activities", []):
            t = a.get("time", "") + (f"-{end_time(a)}" if end_time(a) else "")
            cost = "" if a.get("estimated_cost") is None else f", about {a['estimated_cost']:,.0f}"
            flag = "" if a.get("source_url") else ", unverified"
            lines.append(f"  {t} {a.get('place', '')} [{a.get('category', 'other')}{cost}{flag}]")
    b = plan.get("budget", {})
    if b.get("estimated_total") is not None:
        lines.append(f"Estimated total: {b['estimated_total']:,.0f} {b.get('currency', '')}")
    text = "\n".join(lines)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def enabled() -> bool:
    return bool(get_secret("ELEVENLABS_AGENT_ID"))


def render(plan: dict, on_request) -> None:
    """Mount the voice agent. `on_request(instruction) -> reply text` runs the edit."""
    result = _voice_component()(
        data={"agent_id": get_secret("ELEVENLABS_AGENT_ID"), "trip": trip_summary(plan),
              "script": WIDGET_SCRIPT, "reply": st.session_state.get("voice_reply")},
        key="trippilot_voice",
        on_request_change=lambda: None,
    )
    req = getattr(result, "request", None)
    if req and req.get("id") != st.session_state.get("voice_handled"):
        st.session_state["voice_handled"] = req["id"]
        reply = on_request(req.get("instruction", ""))
        st.session_state["voice_reply"] = {"id": req["id"], "text": reply}
        st.rerun()
