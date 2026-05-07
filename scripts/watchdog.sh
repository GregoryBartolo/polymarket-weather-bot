#!/bin/bash
# Watchdog: relance weather_bot.py si crash
cd "$(dirname "$0")/.."
if ! pgrep -f "python3 weather_bot.py" > /dev/null; then
    echo "$(date): weather_bot mort, relance..." >> watchdog.log
    source venv/bin/activate
    nohup python3 weather_bot.py > /dev/null 2>&1 &
    echo "$(date): relance PID $!" >> watchdog.log
fi
