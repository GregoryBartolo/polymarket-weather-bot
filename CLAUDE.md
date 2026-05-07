# Polymarket Weather Bot — Guide Claude Code

## Architecture
Ne pas relire `weather_bot.py` sauf si on modifie du code. L'architecture complète est dans `docs/ARCHITECTURE.md`.

## CLI — Commandes rapides
```bash
python3 cli.py status       # Dashboard complet (balance + positions + process + erreurs)
python3 cli.py balance      # Balance rapide
python3 cli.py positions    # Positions detaillees (edge, p_true, gain potentiel)
python3 cli.py resolved     # Historique WIN/LOSS
python3 cli.py logs 50      # 50 dernieres lignes de log (filtrees, sans bruit)
python3 cli.py errors       # Erreurs recentes
python3 cli.py pnl          # Analyse P&L (win rate, volume, edge moyen)
python3 cli.py process      # Check si le bot tourne
```

## Commandes système
```bash
# Relancer le weather bot
kill <PID> && sleep 2 && source venv/bin/activate && nohup python3 weather_bot.py > /dev/null 2>&1 &

# Logs en direct
tail -f weather.log
```

## Structure du projet
```
polymarket/
├── cli.py                  # CLI dashboard (utiliser en priorité)
├── weather_bot.py          # Bot principal — weather trading
├── weather_state.json      # État persistant (runtime, non versionné)
├── weather.log             # Logs (runtime, non versionné)
├── .env                    # Credentials (non versionné — voir .env.example)
├── docs/
│   ├── ARCHITECTURE.md     # Architecture détaillée du bot
│   ├── STATUS.md           # État courant du projet
│   ├── ROADMAP.md          # Priorités et plan d'amélioration
│   └── CRITIQUE.md         # Faiblesses connues et idées
├── scripts/
│   ├── watchdog.sh         # Watchdog process
│   ├── test_weather.py     # Tests manuels
│   └── debug_resolver.py   # Debug résolution des marchés
└── tests/                  # Tests automatisés (pytest)
```

## Docs de référence
- `docs/ARCHITECTURE.md` — fonctionnement du bot (pipeline, edge, Kelly, etc.)
- `docs/ROADMAP.md` — avant de proposer des améliorations, consulter ce fichier
- `docs/STATUS.md` — contexte détaillé de l'état actuel
