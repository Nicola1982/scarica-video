# Scarica Video da URL

Programma in **Python** per scaricare video (o solo l'audio in MP3) da internet partendo semplicemente
dall'indirizzo (URL). Basato su [yt-dlp](https://github.com/yt-dlp/yt-dlp), si usa **da riga di comando**
oppure con un'**interfaccia grafica in stile liquid glass** che si apre come una finestra di app
(Edge/Chrome) e funziona in locale sul tuo computer.

> ⚠️ Programma realizzato per uso personale e didattico. Scarica solo contenuti per cui hai i diritti
> o per cui il download è consentito dal sito e dalla legge.

## Caratteristiche

- Scarica da YouTube e da quasi tutti i siti di video online supportati da yt-dlp
- Interfaccia grafica *liquid glass* (finestra app da Edge/Chrome) oppure semplice finestra tkinter
- Uso da riga di comando: uno o più URL, oppure un file di testo con un URL per riga
- Scelta della qualità massima (es. 1080, 720, 480), solo audio MP3 e download di intere playlist
- Supporto ai video con login o limiti d'età tramite i cookie del browser o un file `cookies.txt`
- Ricerca approfondita nella pagina (con browser nascosto) quando il sito non è supportato direttamente
- Al primo avvio installa da solo i componenti necessari (yt-dlp, ffmpeg, componente JavaScript per YouTube)
- Se un sito smette di funzionare, aggiorna yt-dlp e riprova automaticamente
- I video vengono salvati in `Downloads/Video` (cartella modificabile)

## Limiti

- I contenuti protetti da **DRM** (Netflix, Prime Video, Disney+ e simili) **non sono scaricabili**
- Su Chrome, Edge e Brave per Windows la lettura dei cookie può non funzionare: usa Firefox oppure
  un file `cookies.txt`

## Requisiti

- [Python](https://www.python.org/downloads/) **3.9 o superiore**
- Connessione a internet al primo avvio (installazione automatica dei componenti)
- Microsoft Edge o Google Chrome per l'interfaccia liquid glass (in alternativa `--tk`)

## Installazione

```bash
git clone https://github.com/Nicola1982/scarica-video.git
cd scarica-video
```

Oppure scarica il progetto come ZIP da **Code → Download ZIP** ed estrailo. Non serve altro: i componenti
si installano da soli al primo avvio. Se preferisci l'installazione manuale:
`pip install -r requirements.txt`.

## Utilizzo

Interfaccia grafica (senza argomenti):

```bash
python scarica_video.py
```

Esempi da riga di comando:

```bash
python scarica_video.py https://sito.com/video
python scarica_video.py URL1 URL2 URL3
python scarica_video.py -f lista.txt            # un URL per riga
python scarica_video.py URL -q 720              # massimo 720p
python scarica_video.py URL -a                  # solo audio MP3
python scarica_video.py URL -p                  # intera playlist
python scarica_video.py URL -o "D:\Video"       # cartella di destinazione
python scarica_video.py URL --browser firefox   # cookie del browser (video con login)
python scarica_video.py URL --cookies cookies.txt
```

Altre modalità:

```bash
python scarica_video.py --tk          # semplice finestra tkinter
python scarica_video.py --cli         # chiede l'URL da terminale
python scarica_video.py --no-sniff    # niente ricerca con browser nascosto
python scarica_video.py --aggiorna    # aggiorna yt-dlp
```

## Note legali

Il download di contenuti protetti da copyright senza autorizzazione può violare i termini di servizio
dei siti e la legge. L'autore non è responsabile dell'uso che viene fatto del programma.

## Licenza

Distribuito con licenza MIT: vedi il file [LICENSE](LICENSE).

## Autore

Nicola Murari — [github.com/Nicola1982](https://github.com/Nicola1982)

Se il programma ti è stato utile, puoi sostenere lo sviluppo con una donazione libera:
[paypal.me/nmurari](https://paypal.me/nmurari)
