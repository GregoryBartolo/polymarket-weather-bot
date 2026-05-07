# Polymarket Weather Bot

Automated trading bot for weather prediction markets on [Polymarket](https://polymarket.com).

## How it works

1. **Fetch weather forecasts** — NWS (National Weather Service) and Open-Meteo ensemble models for US cities
2. **Compute true probability** (`p_true`) — percentile-based calibration from historical forecast accuracy
3. **Calculate edge** — `edge = p_true - market_price` (positive = market underpricing the outcome)
4. **Place trades** — Kelly criterion sizing when edge exceeds threshold (~5%)
5. **Resolve** — monitor open positions and close at resolution

The bot targets markets like "Will the high temperature in [city] exceed X°F on [date]?" using meteorological data rather than sentiment or news.

## Requirements

- Python 3.12+
- Polymarket account with CLOB API credentials
- [The Odds API](https://the-odds-api.com) key (free tier works)

## Installation

```bash
git clone https://github.com/yourusername/polymarket-weather-bot
cd polymarket-weather-bot

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env with your credentials
```

## Usage

```bash
# Check bot status (balance, positions, process)
python3 cli.py status

# Start the bot
source venv/bin/activate
nohup python3 weather_bot.py > /dev/null 2>&1 &

# Monitor
python3 cli.py logs 50
python3 cli.py positions
python3 cli.py pnl
```

## Project structure

```
├── weather_bot.py       # Main bot
├── cli.py               # Monitoring CLI
├── docs/
│   ├── ARCHITECTURE.md  # Detailed system design
│   ├── ROADMAP.md       # Planned improvements
│   └── CRITIQUE.md      # Known weaknesses
├── scripts/
│   ├── watchdog.sh      # Auto-restart watchdog
│   └── debug_resolver.py
└── tests/               # Pytest test suite
```

See `docs/ARCHITECTURE.md` for a deep dive into the edge calculation, Kelly sizing, and market selection logic.

## Disclaimer

This is an experimental project. Prediction market trading involves real financial risk. Past performance does not guarantee future results. Use at your own risk.
