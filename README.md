# Autochef

<p align="center"><img src="images/logo.png" alt="Autochef" width="320"></p>

En handsfree kökscoach på en Raspberry Pi. Den ser köksbänken genom en kamera, föreslår recept utifrån det som ligger framme och guidar dig steg för steg med röst. Samtalet startar av sig själv när du kommer fram till bänken.

## Hårdvara

- Raspberry Pi 5 med Raspberry Pi OS (64-bit, desktop)
- Logitech Brio 500 (kamera, blå USB-port)
- Jabra Speak2 75 (mikrofon och högtalare, svart USB-port)
- HC-SR505 rörelsesensor: `+` till stift 2 (5V), `-` till stift 6 (jord), `OUT` till stift 11 (GPIO17)

## Så fungerar det

```mermaid
flowchart LR
  subgraph Pi["Raspberry Pi 5"]
    PIR["Rörelsesensor<br/>HC-SR505"]
    Cam["Kamera<br/>Brio 500"]
    Jabra["Mikrofon och högtalare<br/>Jabra Speak2 75"]
    Kitchen["Kökssidan<br/>index.html i Chromium"]
    Server["server.py<br/>FastAPI"]
    PIR -->|rörelse| Server
    Cam --> Kitchen
    Jabra <--> Kitchen
    Kitchen <-->|inställningar, verktyg, händelser| Server
  end

  subgraph Azure["Azure OpenAI"]
    Live["GPT-Live 1.2<br/>röst och video"]
    Luna["GPT-6 Luna<br/>backend"]
    Astra["GPT-6.3 Astra<br/>expert med webbsökning"]
    Live -->|delegering| Luna
  end

  Mac["Dashboard<br/>dashboard.html i webbläsaren"]

  Kitchen <-->|WebRTC: ljud, video, verktygsanrop| Live
  Server -->|skapar samtal med API-nyckeln| Live
  Server -->|expertfrågor med bild| Astra
  Server -->|WebSocket: samtal, timers, kamerabilder| Mac
  Mac -->|inställningar, avsluta samtal| Server
```

- **GPT-Live 1.2** i Azure är rösten du pratar med. Den ser videon och hör dig i realtid via WebRTC.
- **GPT-6 Luna** är backend. GPT-Live lämnar över skärmuppdateringar dit: ingredienser, recept, steg och timers.
- **GPT-6.3 Astra** är experten. Luna skickar dit frågor som kräver webbsökning eller noggrannare analys, tillsammans med en bild från bänken.
- `server.py` (FastAPI) kör på Pi:n. Den håller API-nyckeln och skapar samtal mot Azure. Samtal och expertfrågor kan bara startas från Pi:n själv.
- `web/index.html` är kökssidan. Den körs i Chromium i kioskläge på Pi:n och sköter kamera, ljud och verktyg.
- `web/dashboard.html` visar samtalet, receptet, timers, kamerabilder, backend-anrop och Pi:ns CPU, minne och temperatur. Inställningarna ändras här.

## Konfiguration

Skapa `.env` i projektroten:

```
AZURE_OPENAI_API_KEY=...
AZURE_OPENAI_ENDPOINT=https://<resurs>.openai.azure.com
AZURE_OPENAI_DEPLOYMENT=gpt-live-1.2
AZURE_OPENAI_BACKEND_DEPLOYMENT=gpt-6-luna
AZURE_OPENAI_EXPERT_DEPLOYMENT=gpt-6.3-astra
```

Alla tre modellerna måste vara deployade i samma Azure-resurs.

## Köra lokalt på Macen

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn server:app --port 8080 --env-file .env
```

Öppna http://localhost:8080 och tryck **Starta**. Utan sensor startar samtalet bara via knappen eller med `?autostart`.

## Installera på Pi:n

Från Macen:

```
rsync -a --exclude .venv --exclude .git --exclude __pycache__ --exclude .cursor --exclude settings.json ./ admin@autochef.local:autochef/
```

På Pi:n:

```
sudo apt install chromium
cd ~/autochef
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
mkdir -p ~/.config/systemd/user ~/.config/autostart
cp pi/autochef.service ~/.config/systemd/user/
cp pi/autochef.desktop ~/.config/autostart/
systemctl --user enable --now autochef
```

Ställ in Jabra som standard för ljud in och ut med `wpctl status` och `wpctl set-default <id>`. Starta sedan om Pi:n med `ssh -t admin@autochef.local sudo reboot`.

## Uppdatera

Kör rsync-kommandot igen och starta om tjänsten:

```
ssh admin@autochef.local systemctl --user restart autochef
```

Ändringar i `web/index.html` kräver också att kökssidan laddas om. Gör det inte mitt i ett samtal, eftersom samtalet då avbryts.

## Använda

- Gå fram till bänken så startar samtalet. Det avslutas efter en stunds tystnad utan rörelse, men aldrig medan en timer går.
- Dashboarden finns på http://autochef.local:8080/dashboard. Fungerar den inte i Chrome, använd Safari eller tillåt Chrome under Systeminställningar --> Integritet och säkerhet --> Lokalt nätverk.
- Under **Inställningar** väljer du röst, slår av och på sensorn och kameran, ställer in hur länge sensorn ska se rörelse innan samtalet startar och sätter tidsgränser. Sensorn gäller direkt, resten från nästa samtal.
- Mikrofonknappen i dashboarden mutar mikrofonen under samtalet och blir röd när den är av. Autochef hör dig inte men pratar fortfarande.
- **Avsluta samtal** i dashboarden stoppar samtalet. Sensorn startar inget nytt förrän du har gått från bänken.

![Dashboarden under ett samtal](images/dashboard.png)

## Kostnad

GPT-Live kostar ungefär 0,07 USD per minut. Luna, Astra och webbsökningar kostar extra per anrop.
