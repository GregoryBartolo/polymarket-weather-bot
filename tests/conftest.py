"""Permet d'importer weather_bot.py depuis la racine du projet."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
