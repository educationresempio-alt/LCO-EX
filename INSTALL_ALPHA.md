# Installazione di LCO EX per Windows

Usa Python 3.11 o successivo con Tk e pip. Connettiti a Internet per le dipendenze. Estrai lo ZIP in una cartella scrivibile e apri PowerShell in quella cartella.

~~~powershell
python --version
./scripts/install-alpha.ps1
~~~

Lo script crea un ambiente Python separato, costruisce il pacchetto se parti dai sorgenti e controlla le dipendenze. Nel kit già compilato usa il wheel in dist. Avvia LCO EX dal desktop o dal menu Start. Chiudi LCO EX prima di aggiornarlo e conserva una copia della cartella Data.

Per provare Qwen 3 8B, avvia Ollama in locale con il modello qwen3:8b installato e seleziona AGENTI → PROVA QWEN 3. La prova usa due agenti e dati sintetici. Il motore effettivo è indicato nel risultato. Le temperature dipendono dai sensori disponibili e dai componenti facoltativi descritti nel README.

## Disinstallazione e recupero

Chiudi LCO EX e usa lo script della stessa versione.

~~~powershell
./scripts/uninstall-alpha.ps1
~~~

La cartella predefinita è %LOCALAPPDATA%\LCO\Alpha. La disinstallazione archivia l'intera installazione accanto alla cartella originale e conserva Data. L'archivio occupa spazio su disco. Per ripristinarlo, rinominalo con il nome originale se la destinazione è libera, poi riesegui l'installer per ricreare i collegamenti. Per installazioni di prova usa la stessa opzione -Target con percorso assoluto e -NoShortcuts in entrambi gli script.
