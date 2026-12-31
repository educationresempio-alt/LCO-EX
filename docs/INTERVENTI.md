# LCO EX · Registro di distribuzione

## Alpha 41 post5

**Obiettivo** — Verificare su Windows il codice distribuito, con risultati riproducibili senza archivi di versioni precedenti.

**Modifiche** — La verifica operativa esegue le regressioni correnti con un resoconto XML nuovo. Controlla il ciclo di una soluzione nella memoria, dalla candidatura alla verifica e all'invalidazione dopo la riapertura. Cinque agenti consultano due pagine pubbliche ciascuno, confrontano le fonti salvate nei tre formati e verificano l'argomento. Le prove non effettuano acquisti, candidature o contatti. L'interfaccia legge lo stato corrente e l'integrazione esterna IFEP è facoltativa tramite LCO_IFEP_ROOT.

**Problemi emersi** — Il primo controllo dalla copia pulita ha rilevato file mancanti nella base di conoscenza e nella documentazione. L'indice, la mappa delle dipendenze e la tabella di tracciabilità sono ora inclusi nella wheel. La prova grafica usa le cartelle temporanee di pytest dopo errori intermittenti di caricamento di Tcl su Windows.

**Risultati** — Superate 12 sezioni su 12 sul PC di sviluppo. Tra le verifiche figurano 82 regressioni, 14 prove di interfaccia e 10 letture da fonti pubbliche. I sottoinsiemi di test si sovrappongono alla suite generale. Il collaudo è automatizzato. Non è stato svolto uno studio di usabilità con utenti esterni.

**Distribuzione** — La cronologia pubblica parte dalla copia verificata dei sorgenti. I rapporti, i log, gli archivi di attività e i profili locali restano fuori dalla distribuzione. La procedura è in [DEVELOPMENT.md](../DEVELOPMENT.md).

**Ripristino** — Chiudere LCO EX, archiviare l'installazione e conservare Data. La [guida di installazione](../INSTALL_ALPHA.md) descrive come recuperare la copia precedente.
