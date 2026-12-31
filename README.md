# LCO EX

**Local Code Orchestrator · Alpha 41 post5 · Windows**

[**Scarica LCO EX per Windows**](https://github.com/educationresempio-alt/LCO-EX/releases/download/v0.1.0a41.post5/LCO-EX-Alpha41-post5.zip) · [Installazione](INSTALL_ALPHA.md) · [Collaudo](DEVELOPMENT.md) · [Licenza](LICENSE)

LCO EX riunisce in Mission Control gli agenti locali, le attività in corso, i risultati e le risorse del PC. Puoi capire quali programmi occupano CPU e RAM mentre gli agenti lavorano, controllare le temperature e verificare cosa ha prodotto ogni attività.

## Primo avvio

1. Installa Python 3.11 o successivo con Tk e pip. Estrai lo ZIP in una cartella scrivibile.
2. Apri PowerShell nella cartella che contiene INSTALL_ALPHA.md ed esegui `./scripts/install-alpha.ps1`. Serve Internet per le dipendenze.
3. Apri **LCO EX** dal desktop. In **Sistema / PC** controlla il carico durante il lavoro. I consumi per agente sono stime.
4. Per la prova AI avvia Ollama con `qwen3:8b` già installato e seleziona **Agenti → Prova Qwen 3**. Un agente confronta due cataloghi di esempio. L'altro usa i prezzi verificati per scegliere il totale più basso. Controlla il motore indicato nel risultato.

## Componenti facoltativi e limiti

- Le temperature di CPU e scheda madre richiedono il servizio sensori di Dial AI EX già configurato. La temperatura delle GPU NVIDIA usa nvidia-smi.
- Ollama, i pesi dei modelli, i driver, Codex CLI e Qwen Code CLI si installano separatamente. La prova Qwen può usare llama-cpp-python se già disponibile.
- Le attività possono produrre file, log e rapporti locali. Prima di condividerli controlla che non contengano informazioni personali. Prova l'alpha in una cartella dedicata con copie dei dati.
- La licenza consente l'uso gratuito personale e interno. La redistribuzione di versioni modificate è limitata. Consulta anche gli [avvisi di terze parti](THIRD_PARTY_NOTICES.md).

[Modifiche](CHANGELOG.md) · [Sicurezza](SECURITY.md) · [Registro degli interventi](docs/INTERVENTI.md)
