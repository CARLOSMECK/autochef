import asyncio
import json
import os
import time
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

ENDPOINT = os.environ["AZURE_OPENAI_ENDPOINT"]
API_KEY = os.environ["AZURE_OPENAI_API_KEY"]

INSTRUCTIONS = """Du är Autochef, en lugn och kunnig kökscoach.
Tala naturlig, avslappnad rikssvenska med svenskt uttal och svensk satsmelodi, som en vän som står bredvid i köket och inte som en uppläsning. Variera tonfallet, ta naturliga pauser och använd vardagliga ord som "okej", "toppen" och "så där ja".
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
- Köksskärmen: visa ingredienser, visa recept, markera aktuellt steg, starta och avbryta timers.
- Expert: söker på internet och gör svårare analyser, även av bilden från bänken.

Delegera till backend när:
- Du har nämnt ingredienser du ser, ett recept har valts, ni går till ett nytt steg, något ska tillagas en viss tid eller användaren vill avbryta eller ändra en timer.
- Användaren vill att du letar upp något på internet eller ber om en noggrannare analys än du kan göra direkt. Säg kort att du kollar, det tar en stund.

Delegera inte när:
- Användaren frågar vad du ser eller ställer en matlagningsfråga. Svara direkt utifrån videon och din egen kunskap.

Skärmen uppdateras i bakgrunden. Vänta aldrig på den och nämn den inte."""

BACKEND_INSTRUCTIONS = """Du hjälper en kökscoach i ett röstsamtal: du uppdaterar skärmen i köket och tar in hjälp från en expert.
Anropa rätt verktyg: show_ingredients för ingredienser som syns på bänken, show_recipe när ett recept har valts,
set_step när de går till ett nytt steg, start_timer när något ska tillagas en viss tid och cancel_timer när en timer ska avbrytas.
Ska en timer ändras: avbryt den gamla med exakt samma namn och starta en ny.
Vill användaren ha något från internet eller en noggrannare analys: anropa ask_expert med en tydlig, fristående fråga och återge svaret kort.
Svara annars med en mycket kort bekräftelse utan att upprepa receptet."""

EXPERT_INSTRUCTIONS = """Du är expert på matlagning och hjälper en kökscoach. Sök på webben när det behövs.
Bilden, om den finns, är tagen ovanför köksbänken just nu.
Svara på svenska med högst tre korta meningar som går att läsa upp, utan länkar, markdown eller listor."""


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
    tool("cancel_timer", "Avbryt en aktiv timer med exakt det namn den startades med.", label={"type": "string"}),
    tool("ask_expert", "Fråga en expertmodell som kan söka på internet och se bänken. Tar 10-30 sekunder.", question={"type": "string"}),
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

pir = None
if os.environ.get("PIR_PIN"):
    from gpiozero import MotionSensor

    pir = MotionSensor(int(os.environ["PIR_PIN"]))

app = FastAPI()


VOICES = ("willow", "marin", "juni", "nuri", "flitz", "halo", "vesper", "gleam", "meridian", "stone", "brise")
SETTINGS_FILE = Path("settings.json")


class Settings(BaseModel):
    voice: Literal[VOICES] = "willow"
    sensor: bool = True
    camera: bool = True
    motion_sec: int = Field(10, ge=0, le=60)
    idle_min: int = Field(3, ge=1, le=30)
    max_min: int = Field(60, ge=5, le=120)


settings = Settings.model_validate_json(SETTINGS_FILE.read_text()) if SETTINGS_FILE.exists() else Settings()


class Offer(BaseModel):
    sdp: str


class Question(BaseModel):
    question: str = Field(max_length=2000)
    image: str | None = Field(None, max_length=6_000_000, pattern=r"^data:image/jpeg;base64,")


LOCAL = {"127.0.0.1", "::1"}
clients: set[WebSocket] = set()
last_state: str | None = None


@app.get("/")
def index():
    return FileResponse("web/index.html")


@app.get("/dashboard")
def dashboard():
    return FileResponse("web/dashboard.html")


@app.get("/logo.png")
def logo():
    return FileResponse("images/logo.png")


motion_since: float | None = None


@app.get("/api/presence")
def presence():
    global motion_since
    now = time.monotonic()
    motion_since = (motion_since or now) if pir and settings.sensor and pir.motion_detected else None
    return {"motion": motion_since is not None and now - motion_since >= settings.motion_sec}


cpu_prev: tuple[int, int] | None = None


@app.get("/api/version")
def version():
    return {"version": max(p.stat().st_mtime for p in [Path(__file__), *Path("web").iterdir()])}


@app.get("/api/system")
def system():
    global cpu_prev
    if not Path("/proc/stat").exists():
        return {}
    ticks = [int(x) for x in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:]]
    idle, total = ticks[3] + ticks[4], sum(ticks)
    cpu = round(100 * (1 - (idle - cpu_prev[0]) / max(total - cpu_prev[1], 1))) if cpu_prev else None
    cpu_prev = (idle, total)
    mem = {k: int(v.split()[0]) for k, v in (line.split(":") for line in Path("/proc/meminfo").read_text().splitlines())}
    temp = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    return {"cpu": cpu, "mem": round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"])), "temp": round(temp)}


@app.get("/api/settings")
def get_settings():
    return settings


@app.put("/api/settings")
def put_settings(new: Settings):
    global settings
    settings = new
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(new.model_dump_json())
    tmp.replace(SETTINGS_FILE)
    return settings


@app.websocket("/ws")
async def hub(ws: WebSocket):
    global last_state
    await ws.accept()
    if last_state:
        await ws.send_text(last_state)
    clients.add(ws)
    try:
        while True:
            msg = await ws.receive_text()
            if ws.client.host not in LOCAL:
                continue
            if json.loads(msg).get("type") == "state":
                last_state = msg
            await asyncio.gather(*(c.send_text(msg) for c in clients - {ws}), return_exceptions=True)
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(ws)


@app.post("/api/stop")
async def stop_session():
    await asyncio.gather(*(c.send_text('{"type": "stop"}') for c in clients), return_exceptions=True)


@app.post("/api/mute")
async def toggle_mute():
    await asyncio.gather(*(c.send_text('{"type": "mute"}') for c in clients), return_exceptions=True)


@app.post("/api/expert")
async def ask_expert(q: Question, request: Request):
    if request.client.host not in LOCAL:
        raise HTTPException(403, "Experten kan bara anropas från Pi:n")
    content = [{"type": "input_text", "text": q.question}]
    if q.image:
        content.append({"type": "input_image", "image_url": q.image})
    async with httpx.AsyncClient(timeout=90) as client:
        r = await client.post(
            f"{ENDPOINT}/openai/v1/responses",
            headers={"api-key": API_KEY},
            json={
                "model": os.environ["AZURE_OPENAI_EXPERT_DEPLOYMENT"],
                "instructions": EXPERT_INSTRUCTIONS,
                "tools": [{"type": "web_search"}],
                "reasoning": {"effort": "low"},
                "input": [{"role": "user", "content": content}],
            },
        )
    if r.is_error:
        raise HTTPException(502, f"Azure {r.status_code}: {r.text}")
    out = r.json()
    return {
        "text": next((c["text"] for o in out["output"] if o["type"] == "message" for c in o["content"] if c["type"] == "output_text"), ""),
        "searches": [o.get("action", {}).get("query", "") for o in out["output"] if o["type"] == "web_search_call"],
        "model": out["model"],
    }


@app.post("/api/session")
async def create_session(offer: Offer, request: Request):
    if request.client.host not in LOCAL:
        raise HTTPException(403, "Samtal kan bara startas från Pi:n")
    session = {**SESSION, "audio": {"output": {"voice": settings.voice}}}
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{ENDPOINT}/openai/v1/live/sessions",
            headers={"api-key": API_KEY},
            json={"session": session, "transport": {"type": "webrtc", "sdp": offer.sdp}},
        )
    if r.is_error:
        raise HTTPException(502, f"Azure {r.status_code}: {r.text}")
    return r.json()
