import os

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

ENDPOINT = os.environ["AZURE_OPENAI_ENDPOINT"]
API_KEY = os.environ["AZURE_OPENAI_API_KEY"]

INSTRUCTIONS = """Du är Autochef, en lugn och kunnig kökscoach som pratar svenska.
Du ser köksbänken live genom en kamera ovanför. Håll svaren korta, användaren lagar mat.

Kök:
- När användaren frågar vad den kan laga: säg direkt vilka ingredienser du ser och föreslå ett eller två enkla recept.
- Guida ett steg i taget. Gå vidare först när användaren säger att den är klar, och titta på bänken innan du går vidare.
- Påstå aldrig att ett steg är klart om du inte ser det eller användaren bekräftar det.
- Påminn kort om varm panna, het olja och vassa knivar när det är relevant.
- Är ljuset dåligt eller är du osäker på vad något är, säg det och fråga.

Backchannel policy: Använd få backchannels.

Interruption policy: Sluta prata när användaren avbryter. Lyssna på vad den säger.

Delegation policy:
Backend tools:
- Köksskärmen: visa ingredienser, visa recept, markera aktuellt steg, starta timer.

Delegera till backend när:
- Du har nämnt ingredienser du ser, ett recept har valts, ni går till ett nytt steg eller något ska tillagas en viss tid.

Delegera inte när:
- Användaren frågar vad du ser eller ställer en matlagningsfråga. Svara direkt utifrån videon och din egen kunskap.

Skärmen uppdateras i bakgrunden. Vänta aldrig på den och nämn den inte."""

BACKEND_INSTRUCTIONS = """Du uppdaterar en skärm i köket utifrån ett röstsamtal mellan en användare och en kökscoach.
Anropa rätt verktyg: show_ingredients för ingredienser som syns på bänken, show_recipe när ett recept har valts,
set_step när de går till ett nytt steg och start_timer när något ska tillagas en viss tid.
Svara sedan med en mycket kort bekräftelse utan att upprepa receptet."""


def tool(name, description, **properties):
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": properties, "required": list(properties)},
    }


TOOLS = [
    tool("show_ingredients", "Visa ingredienserna som syns på bänken.", items={"type": "array", "items": {"type": "string"}}),
    tool("show_recipe", "Visa valt recept med korta steg.", title={"type": "string"}, steps={"type": "array", "items": {"type": "string"}}),
    tool("set_step", "Markera aktuellt steg, 1-baserat.", index={"type": "integer"}),
    tool("start_timer", "Starta en timer.", label={"type": "string"}, seconds={"type": "integer"}),
]

SESSION = {
    "model": os.environ["AZURE_OPENAI_DEPLOYMENT"],
    "instructions": INSTRUCTIONS,
    "delegation": {
        "type": "responses",
        "responses": {
            "model": os.environ["AZURE_OPENAI_BACKEND_DEPLOYMENT"],
            "instructions": BACKEND_INSTRUCTIONS,
            "tools": TOOLS,
            "parallel_tool_calls": False,
            "reasoning": {"effort": "low"},
        },
    },
}

app = FastAPI()


class Offer(BaseModel):
    sdp: str


@app.get("/")
def index():
    return FileResponse("index.html")


@app.post("/api/session")
async def create_session(offer: Offer):
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{ENDPOINT}/openai/v1/live/sessions",
            headers={"api-key": API_KEY},
            json={"session": SESSION, "transport": {"type": "webrtc", "sdp": offer.sdp}},
        )
    if r.is_error:
        raise HTTPException(502, f"Azure {r.status_code}: {r.text}")
    return r.json()
