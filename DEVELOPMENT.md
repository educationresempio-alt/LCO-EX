# Verifica di LCO EX

Da una copia pulita, usa un ambiente virtuale Python 3.11 o successivo con Tk. Esegui i comandi in sequenza nella cartella principale.

~~~powershell
python -m pip install -e . build
python -m pytest -q -rs
python scripts/audit_mission.py
python scripts/golden_a41.py --public-sources
~~~

Il controllo finale esegue le regressioni correnti, verifica la memoria dopo riapertura e invalidazione, poi controlla i rapporti di ricerca. L'opzione --public-sources abilita dieci richieste GET agli URL in [current_checks.py](scripts/current_checks.py). Senza questa opzione il collaudo resta incompleto. I siti possono cambiare o limitare le richieste. Il controllo verifica provenienza, pertinenza e coerenza dei file. Non certifica prezzi, quotazioni o offerte.

Il comando `./scripts/acceptance/check-release.ps1` crea un ambiente temporaneo su Windows, compila il pacchetto, verifica l'interfaccia, il rifiuto del consenso simulato, la ripresa, l'esportazione e il ripristino. Conserva le prove solo sul PC. Per verificare l'inferenza vera con Ollama usa il comando `python -m lco.agents.qwen_trial ./artifacts/qwen --ollama` nell'ambiente installato.
