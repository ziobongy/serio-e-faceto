# Serio e faceto

Notizie dal mondo e cose divertenti, senza server. GitHub Actions esegue `aggiorna.py`, che legge i feed, scrive `sito/notizie.json` e manda gli avvisi su Telegram. GitHub Pages mostra l'app.

## Messa online

Serve [GitHub CLI](https://cli.github.com) (`brew install gh`, poi `gh auth login`). Dalla cartella del progetto:

```bash
git init -b main
git add .
git commit -m "Prima versione"
gh repo create serio-e-faceto --public --source=. --push
gh api -X POST 'repos/{owner}/{repo}/pages' -f build_type=workflow
gh workflow run aggiorna.yml
```

Il primo avvio, partito con il push, può fallire perché Pages non era ancora attivo: conta quello lanciato con l'ultimo comando.

L'app sarà su `https://TUO-UTENTE.github.io/serio-e-faceto/`. Aprila dal telefono e scegli "Aggiungi a schermata Home".

Il repository è pubblico: chiunque può vedere codice, fonti e notizie scaricate. I segreti di Telegram restano nascosti.

## Avvisi su Telegram

1. Su Telegram scrivi a **@BotFather**, manda `/newbot` e copia il token.
2. Apri il tuo nuovo bot e mandagli un messaggio qualsiasi.
3. Apri nel browser `https://api.telegram.org/botTOKEN/getUpdates` e copia il numero in `chat` → `id`.
4. Salva i due valori. Il comando li chiede senza mostrarli:

```bash
gh secret set TELEGRAM_TOKEN
gh secret set TELEGRAM_CHAT_ID
```

Senza questi valori l'app funziona lo stesso, ma non manda avvisi.

## Cambiare fonti e regole

Tutto è in `fonti.json`.

- `testate_minime_per_avviso`: quante testate devono riportare lo stesso fatto. Il valore iniziale è 3 su 4. Con 2 arrivano più avvisi.
- `avvisi_massimi_al_giorno`, `avvisi_massimi_per_giro`, `avvisi_massimi_per_tema`, orari di silenzio e del riepilogo serale (ora italiana).
- `feed`: aggiungi un oggetto con nome, sezione (`serio` o `faceto`), categoria e URL. Con `escludi` scarti i titoli che corrispondono a un’espressione regolare.
- `sezione` può essere anche `tech`. `etichette` sposta le voci in un’altra categoria in base ai tag del feed, `escludi_etichette` le scarta.
- `github`: nuovi repository con più stelle, con `giorni` di età massima e `quanti` mostrarne.
- `youtube`: indica `handle` (come `@NomeCanale`) oppure `id` (inizia con `UC`).

Lo script confronta titoli e sommari: le parole rare pesano di più, quelle comuni di meno. La sensibilità si regola con `SOGLIA` in `aggiorna.py`. Ogni tanto unirà o separerà storie per errore.

## Prova sul computer

Serve Python 3.11 o successivo, nessuna dipendenza.

```bash
python3 -m unittest
python3 aggiorna.py
python3 -m http.server -d sito
```

## Ritardi

Il workflow è programmato ogni 30 minuti dalle 6 alle 23 circa, ma GitHub non garantisce gli orari: può partire con ore di ritardo o saltare un giro. Per aggiornare subito: `gh workflow run aggiorna.yml`.

Se una fonte non risponde restano le sue ultime voci, e lo vedi in fondo alla scheda Avvisi.
