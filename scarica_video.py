#!/usr/bin/env python3
"""
scarica_video.py - Scarica video (o solo audio) da quasi qualsiasi sito, partendo dall'URL.

Uso rapido:
    python scarica_video.py https://sito.com/video
    python scarica_video.py URL1 URL2 URL3
    python scarica_video.py -f lista.txt           # un URL per riga
    python scarica_video.py URL -q 720             # massimo 720p
    python scarica_video.py URL -a                 # solo audio MP3
    python scarica_video.py URL -p                 # intera playlist
    python scarica_video.py URL --browser chrome   # usa i cookie del browser (video con login)
    python scarica_video.py                        # senza argomenti: apre l'interfaccia grafica (liquid glass)
    python scarica_video.py --tk                   # ...oppure la semplice finestra tkinter
    python scarica_video.py --cli                  # senza argomenti: chiede l'URL da terminale
    python scarica_video.py --aggiorna             # aggiorna yt-dlp

Al primo avvio installa da solo yt-dlp e ffmpeg (via pip). Serve solo Python 3.9+.
Se un sito smette di funzionare, il programma aggiorna yt-dlp e riprova da solo.
"""
import argparse
import html as htmllib
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

RETRY_FLAG = "SCARICA_VIDEO_RETRIED"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")
NOCURL_MARK = Path.home() / ".scarica_video_no_curlcffi"
# per i sottoprocessi usiamo python.exe (con pythonw stdout/stderr non esistono)
PYEXE = sys.executable
if os.name == "nt" and PYEXE.lower().endswith("pythonw.exe") and os.path.exists(PYEXE[:-5] + ".exe"):
    PYEXE = PYEXE[:-5] + ".exe"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def pulisci(msg):
    msg = ANSI_RE.sub("", str(msg))
    return re.sub(r"(ERROR:\s*)+", "ERROR: ", msg).strip()


def errore_cookie(msg):
    low = msg.lower()
    return any(k in low for k in ("dpapi", "failed to decrypt", "cookie"))


YT_RE = re.compile(r"(youtube\.com|youtu\.be|youtube-nocookie\.com)", re.I)


# ----------------------------------------------------------------- dipendenze
def run_quiet(cmd):
    """Esegue un comando senza finestre/console (funziona anche con pythonw)."""
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       creationflags=0x08000000 if os.name == "nt" else 0)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "errore sconosciuto").strip()[-400:])


def pip_install(*pkgs, upgrade=False):
    cmd = [PYEXE, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
    if upgrade:
        cmd.append("--upgrade")
    run_quiet(cmd + list(pkgs))


def _pip_ytdlp(upgrade=False):
    """yt-dlp + curl-cffi (serve a simulare un vero browser sui siti anti-bot)."""
    try:
        pip_install("yt-dlp[default,curl-cffi]", upgrade=upgrade)
    except Exception:
        NOCURL_MARK.touch()  # non riprovare ogni volta
        pip_install("yt-dlp[default]", upgrade=upgrade)


def ensure_ytdlp():
    try:
        import yt_dlp  # noqa: F401
        have = True
    except ImportError:
        have = False
    try:
        import curl_cffi  # noqa: F401
        have_curl = True
    except ImportError:
        have_curl = NOCURL_MARK.exists()
    if not (have and have_curl):
        print("Installo i componenti necessari (una tantum)...")
        _pip_ytdlp()
    import yt_dlp
    return yt_dlp


def js_runtime_opts(log=print):
    """YouTube richiede un runtime JavaScript (Deno). Usa quello presente o lo installa via pip."""
    for nome in ("deno", "node", "bun"):
        path = shutil.which(nome)
        if path:
            return {"js_runtimes": {nome: {"path": path}}}
    try:
        try:
            import deno
        except ImportError:
            log("  YouTube: installo il componente JavaScript (Deno, una tantum)...")
            pip_install("deno")
            import deno
        return {"js_runtimes": {"deno": {"path": deno.find_deno_bin()}}}
    except Exception as e:
        log(f"  (Deno non installabile: {e})")
        return {}


def find_ffmpeg():
    """ffmpeg di sistema se c'e', altrimenti quello incluso in imageio-ffmpeg."""
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg
    except ImportError:
        try:
            print("Installo ffmpeg (una tantum)...")
            pip_install("imageio-ffmpeg")
            import imageio_ffmpeg
        except Exception:
            return None
    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


# ------------------------------------------------------------------- download
def _fmt_speed(b):
    if not b:
        return ""
    for unit in ("B/s", "KB/s", "MB/s"):
        if b < 1024:
            return f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} GB/s"


def make_hook(on_progress):
    """Hook di yt-dlp che chiama on_progress(percentuale, testo)."""
    def hook(d):
        if d["status"] == "downloading":
            done = d.get("downloaded_bytes") or 0
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            pct = done / tot * 100 if tot else 0
            eta = d.get("eta")
            eta_s = f"ETA {int(eta) // 60}:{int(eta) % 60:02d}" if eta is not None else ""
            on_progress(pct, f"{pct:5.1f}%   {_fmt_speed(d.get('speed'))}   {eta_s}")
        elif d["status"] == "finished":
            on_progress(100, "Download completato, elaboro...")
    return hook


def cli_progress(pct, text):
    print(f"\r  {text}        ", end="", flush=True)


def build_opts(args, ffmpeg, on_progress=None):
    outdir = Path(args.out).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)

    opts = {
        "outtmpl": str(outdir / "%(title).120s [%(id)s].%(ext)s"),
        "noplaylist": not args.playlist,
        "windowsfilenames": True,
        "retries": 10,
        "fragment_retries": 10,
        "concurrent_fragment_downloads": 4,
        "progress_hooks": [make_hook(on_progress or cli_progress)],
        "noprogress": True,
        "no_color": True,
        "quiet": True,
        "no_warnings": True,
    }
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg

    if args.audio:
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
        ]
    else:
        if args.quality:
            h = args.quality
            opts["format"] = f"bv*[height<={h}]+ba/b[height<={h}]/b"
        else:
            opts["format"] = "bv*+ba/b"
        # preferisce codec compatibili con qualsiasi lettore (mp4/m4a)
        opts["format_sort"] = ["res", "ext:mp4:m4a"]
        opts["merge_output_format"] = "mp4"

    if args.cookies:
        opts["cookiefile"] = args.cookies
    if args.browser:
        opts["cookiesfrombrowser"] = (args.browser,)
    return opts


def download(yt_dlp, urls, args, log=print, on_progress=None):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        log("ATTENZIONE: ffmpeg non trovato, alcuni video potrebbero non unirsi/convertirsi.")
    opts = build_opts(args, ffmpeg, on_progress)

    if any(YT_RE.search(u) for u in urls):
        opts.update(js_runtime_opts(log))
    sniff = getattr(args, "sniff", True)
    ok, errori = 0, []
    for url in urls:
        log(f"\n> {url}")
        err = _scarica(yt_dlp, opts, url)
        if err and "cookiesfrombrowser" in opts and errore_cookie(err):
            log("  Non riesco a leggere i cookie del browser (Chrome, Edge e Brave su Windows li proteggono).")
            log("  Riprovo senza cookie. Per i video che richiedono l'accesso usa Firefox oppure un file cookies.txt.")
            opts.pop("cookiesfrombrowser", None)
            err = _scarica(yt_dlp, opts, url)
        if err and "DRM" not in err.upper():
            err = _fallback(yt_dlp, opts, url, err, sniff, log)
        if err is None:
            ok += 1
        else:
            low = err.lower()
            if "DRM" in err.upper():
                err = "contenuto protetto da DRM (Netflix, Prime, Disney+...): non scaricabile."
            elif "not a bot" in low or "sign in" in low or "confirm your age" in low:
                err += ("\n  Suggerimento: questo video richiede l'accesso. Scegli Firefox (dove sei loggato su "
                        "YouTube) oppure un file cookies.txt nella lista dei cookie.")
            errori.append((url, err))
            log(f"\n  ERRORE: {err}")
    return ok, errori


# ------------------------------------------------- tentativi per i siti "difficili"
MEDIA_RE = re.compile(
    r"""https?://[^\s"'<>\\]+?\.(?:m3u8|mpd|mp4|webm|mkv|m4v|mov)(?:\?[^\s"'<>\\]*)?""", re.I)


def _scarica(yt_dlp, opts, target):
    """Ritorna None se ok, altrimenti il messaggio d'errore."""
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([target])
        return None
    except yt_dlp.utils.YoutubeDLError as e:
        return pulisci(e)


def _ordina(cands):
    """Prima i manifest (m3u8/mpd), poi i file video; niente duplicati."""
    visti, out = set(), []
    for c in cands:
        c = htmllib.unescape(c)
        if c not in visti:
            visti.add(c)
            out.append(c)
    manifest = [c for c in out if re.search(r"\.(m3u8|mpd)(\?|$)", c, re.I)]
    resto = [c for c in out if c not in manifest and not re.search(r"\.(ts|m4s)(\?|$)", c, re.I)]
    return (manifest + resto)[:6]


def cerca_nella_pagina(url):
    """Scarica l'HTML e cerca link diretti a video/manifest (anche dentro gli script)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "it,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=30) as r:
        testo = r.read(6_000_000).decode("utf-8", "ignore")
    return _ordina(MEDIA_RE.findall(testo.replace("\\/", "/")))


def cerca_con_browser(url, log, attesa=12):
    """Apre la pagina in Chromium nascosto e intercetta le richieste di rete di video."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log("  Installo il browser nascosto (una tantum, circa 150 MB)...")
        pip_install("playwright")
        run_quiet([PYEXE, "-m", "playwright", "install", "chromium"])
        from playwright.sync_api import sync_playwright

    trovati = []

    def on_resp(resp):
        u, ct = resp.url, (resp.headers.get("content-type") or "").lower()
        if re.search(r"\.(m3u8|mpd)(\?|$)", u, re.I) or "mpegurl" in ct or "dash+xml" in ct:
            trovati.append(u)
        elif ct.startswith("video/") and "mp2t" not in ct:
            trovati.append(u)

    with sync_playwright() as p:
        br = p.chromium.launch(headless=True)
        page = br.new_context(user_agent=UA).new_page()
        page.on("response", on_resp)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(3000)
            for sel in ("button[aria-label*='play' i]", ".vjs-big-play-button", "video",
                        "[class*='play' i]"):
                try:
                    page.click(sel, timeout=1500)
                    break
                except Exception:
                    pass
            page.wait_for_timeout(attesa * 1000)
        except Exception:
            pass  # timeout della pagina: usiamo quello che abbiamo intercettato
        finally:
            br.close()
    return _ordina(trovati)


def _prova_candidati(yt_dlp, opts, pagina, cands, log):
    o = dict(opts, http_headers={"Referer": pagina, "User-Agent": UA})
    for c in cands:
        log(f"  Provo: {c[:110]}")
        if _scarica(yt_dlp, o, c) is None:
            return True
    return False


def _fallback(yt_dlp, opts, url, err_originale, sniff, log):
    """Tentativi successivi quando yt-dlp da solo non riesce. Ritorna None se ok."""
    # 1) simula un vero browser (siti con protezione anti-bot)
    try:
        import curl_cffi  # noqa: F401
        from yt_dlp.networking.impersonate import ImpersonateTarget
        log("  Riprovo simulando un browser...")
        if _scarica(yt_dlp, dict(opts, impersonate=ImpersonateTarget.from_str("chrome")), url) is None:
            return None
    except Exception:
        pass

    # 2) cerca i link ai video nel codice della pagina
    try:
        log("  Cerco il video nel codice della pagina...")
        if _prova_candidati(yt_dlp, opts, url, cerca_nella_pagina(url), log):
            return None
    except Exception as e:
        log(f"  (ricerca nella pagina non riuscita: {e})")

    # 3) apre la pagina in un browser nascosto e intercetta il flusso video
    if sniff:
        try:
            log("  Apro la pagina in un browser nascosto per intercettare il video...")
            if _prova_candidati(yt_dlp, opts, url, cerca_con_browser(url, log), log):
                return None
        except Exception as e:
            log(f"  (browser nascosto non riuscito: {e})")

    return err_originale


def update_ytdlp():
    print("Aggiorno yt-dlp...")
    _pip_ytdlp(upgrade=True)


def gui_tk():
    import argparse as _ap
    import queue
    import threading
    import tkinter as tk
    from tkinter import filedialog, ttk

    root = tk.Tk()
    root.title("Scarica Video")
    root.geometry("660x540")
    root.minsize(560, 480)
    q = queue.Queue()

    frm = ttk.Frame(root, padding=10)
    frm.pack(fill="both", expand=True)

    ttk.Label(frm, text="URL dei video (uno per riga):").pack(anchor="w")
    txt_url = tk.Text(frm, height=4, wrap="none")
    txt_url.pack(fill="x", pady=(2, 8))
    txt_url.focus_set()

    # cartella di destinazione
    row = ttk.Frame(frm)
    row.pack(fill="x", pady=2)
    ttk.Label(row, text="Cartella:").pack(side="left")
    var_out = tk.StringVar(value=str(Path.home() / "Downloads" / "Video"))
    ttk.Entry(row, textvariable=var_out).pack(side="left", fill="x", expand=True, padx=6)

    def sfoglia():
        d = filedialog.askdirectory(initialdir=var_out.get() if Path(var_out.get()).exists() else None)
        if d:
            var_out.set(d)

    ttk.Button(row, text="Sfoglia...", command=sfoglia).pack(side="left")

    # opzioni
    opt = ttk.Frame(frm)
    opt.pack(fill="x", pady=6)
    var_audio = tk.BooleanVar(value=False)
    ttk.Radiobutton(opt, text="Video", variable=var_audio, value=False).pack(side="left")
    ttk.Radiobutton(opt, text="Solo audio (MP3)", variable=var_audio, value=True).pack(side="left", padx=(8, 16))
    ttk.Label(opt, text="Qualità max:").pack(side="left")
    var_q = tk.StringVar(value="Migliore")
    ttk.Combobox(opt, textvariable=var_q, state="readonly", width=9,
                 values=["Migliore", "1080", "720", "480", "360"]).pack(side="left", padx=6)
    var_pl = tk.BooleanVar(value=False)
    ttk.Checkbutton(opt, text="Intera playlist", variable=var_pl).pack(side="left", padx=10)

    var_sniff = tk.BooleanVar(value=True)
    ttk.Checkbutton(frm, variable=var_sniff,
                    text="Ricerca approfondita se il sito non è supportato "
                         "(browser nascosto, ~150 MB la prima volta)").pack(anchor="w")

    opt2 = ttk.Frame(frm)
    opt2.pack(fill="x", pady=2)
    ttk.Label(opt2, text="Cookie dal browser (per video con login):").pack(side="left")
    var_br = tk.StringVar(value="nessuno")
    ttk.Combobox(opt2, textvariable=var_br, state="readonly", width=10,
                 values=["nessuno", "chrome", "firefox", "edge", "brave"]).pack(side="left", padx=6)

    # pulsanti
    btns = ttk.Frame(frm)
    btns.pack(fill="x", pady=8)
    btn_go = ttk.Button(btns, text="Scarica")
    btn_go.pack(side="left")
    btn_upd = ttk.Button(btns, text="Aggiorna yt-dlp")
    btn_upd.pack(side="left", padx=8)

    def apri_cartella():
        p = Path(var_out.get())
        p.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(p))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])

    ttk.Button(btns, text="Apri cartella", command=apri_cartella).pack(side="left")

    bar = ttk.Progressbar(frm, maximum=100)
    bar.pack(fill="x")
    lbl = ttk.Label(frm, text="Pronto.")
    lbl.pack(anchor="w", pady=(2, 6))

    log_box = tk.Text(frm, height=10, state="disabled", wrap="word")
    log_box.pack(fill="both", expand=True)

    def log(m):
        q.put(("log", m))

    def worker(urls, a):
        try:
            log("Controllo componenti...")
            yt = ensure_ytdlp()
            ok, err = download(yt, urls, a, log=log,
                               on_progress=lambda p, t: q.put(("prog", (p, t))))
            q.put(("done", (ok, len(urls), err)))
        except Exception as e:
            log(f"ERRORE: {e}")
            q.put(("done", (0, len(urls), [("", str(e))])))

    def avvia():
        urls = [u.strip() for u in txt_url.get("1.0", "end").splitlines() if u.strip()]
        if not urls:
            lbl.config(text="Incolla almeno un URL.")
            return
        qual = var_q.get()
        a = _ap.Namespace(
            out=var_out.get().strip() or str(Path.home() / "Downloads" / "Video"),
            quality=int(qual) if qual.isdigit() else None,
            audio=var_audio.get(),
            playlist=var_pl.get(),
            browser=None if var_br.get() == "nessuno" else var_br.get(),
            cookies=None,
            sniff=var_sniff.get(),
        )
        btn_go.config(state="disabled")
        btn_upd.config(state="disabled")
        bar["value"] = 0
        lbl.config(text="Download in corso...")
        threading.Thread(target=worker, args=(urls, a), daemon=True).start()

    def aggiorna():
        def run():
            try:
                log("Aggiorno yt-dlp...")
                update_ytdlp()
                log("yt-dlp aggiornato. Chiudi e riapri il programma per usare la nuova versione.")
            except Exception as e:
                log(f"Aggiornamento non riuscito: {e}")
            q.put(("done", None))
        btn_go.config(state="disabled")
        btn_upd.config(state="disabled")
        threading.Thread(target=run, daemon=True).start()

    btn_go.config(command=avvia)
    btn_upd.config(command=aggiorna)

    def pump():
        try:
            while True:
                kind, val = q.get_nowait()
                if kind == "log":
                    log_box.config(state="normal")
                    log_box.insert("end", val + "\n")
                    log_box.see("end")
                    log_box.config(state="disabled")
                elif kind == "prog":
                    bar["value"] = val[0]
                    lbl.config(text=val[1])
                elif kind == "done":
                    btn_go.config(state="normal")
                    btn_upd.config(state="normal")
                    if val:
                        ok, tot, err = val
                        bar["value"] = 100 if ok else 0
                        txt = f"Fatto: {ok}/{tot} scaricati."
                        if err:
                            txt += " Se un sito non va, prova 'Aggiorna yt-dlp'."
                        lbl.config(text=txt)
        except queue.Empty:
            pass
        root.after(100, pump)

    root.bind("<Control-Return>", lambda e: avvia())
    pump()
    root.mainloop()


# ------------------------------------------------- interfaccia "liquid glass" (web)
PAGINA = r"""<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<title>Scarica Video</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<style>
:root{
  --text:#f6f8ff; --muted:rgba(232,238,255,.66);
  font-family:"SF Pro Display","Segoe UI Variable Display","Segoe UI",system-ui,sans-serif;
}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{color:var(--text);background:#0a0e1f;overflow:hidden}
.bg{position:fixed;inset:0;background:
  radial-gradient(1100px 700px at 10% 5%,#2b1d78 0%,transparent 60%),
  radial-gradient(900px 700px at 100% 25%,#0a6a86 0%,transparent 60%),
  radial-gradient(1000px 800px at 45% 115%,#86205f 0%,transparent 60%),#0a0e1f}
.blob{position:fixed;border-radius:50%;filter:blur(70px);opacity:.7;animation:float 20s ease-in-out infinite alternate}
.b1{width:440px;height:440px;left:-90px;top:-70px;background:#5b6dff}
.b2{width:380px;height:380px;right:-80px;top:32%;background:#17c3c3;animation-delay:-6s}
.b3{width:420px;height:420px;left:32%;bottom:-170px;background:#ff5fa2;animation-delay:-12s}
@keyframes float{to{transform:translate(70px,-50px) scale(1.15)}}
.wrap{position:relative;height:100%;overflow:auto;padding:28px 18px;display:flex}
.card{margin:auto;width:100%;max-width:780px;padding:30px 30px 22px}

.glass{position:relative;border-radius:30px;
  background:linear-gradient(135deg,rgba(255,255,255,.20),rgba(255,255,255,.06));
  backdrop-filter:blur(30px) saturate(190%);-webkit-backdrop-filter:blur(30px) saturate(190%);
  border:1px solid rgba(255,255,255,.18);
  box-shadow:0 30px 70px rgba(0,0,0,.40),inset 0 1px 0 rgba(255,255,255,.55),
             inset 0 -1px 0 rgba(255,255,255,.10),inset 0 0 40px rgba(255,255,255,.05)}
.glass::before{content:"";position:absolute;inset:0;border-radius:inherit;padding:1.5px;pointer-events:none;
  background:linear-gradient(140deg,rgba(255,255,255,.85),rgba(255,255,255,0) 32%,rgba(255,255,255,0) 66%,rgba(255,255,255,.40));
  -webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);
  -webkit-mask-composite:xor;mask-composite:exclude}
.glass::after{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;
  background:radial-gradient(380px circle at var(--mx,50%) var(--my,0%),rgba(255,255,255,.16),transparent 45%)}

header{display:flex;align-items:center;gap:16px;margin-bottom:22px}
.logo{width:56px;height:56px;border-radius:18px;display:grid;place-items:center;flex:none;
  background:linear-gradient(145deg,rgba(255,255,255,.38),rgba(255,255,255,.08));
  border:1px solid rgba(255,255,255,.35);box-shadow:0 8px 24px rgba(80,100,255,.45),inset 0 1px 0 rgba(255,255,255,.7)}
h1{font-size:28px;margin:0;letter-spacing:-.02em;font-weight:650}
.muted{color:var(--muted);font-size:14px;margin:3px 0 0}
.lbl{display:block;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);margin:16px 0 7px}

.field{width:100%;color:var(--text);font:inherit;font-size:15px;padding:13px 16px;border-radius:20px;outline:none;
  background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.18);
  box-shadow:inset 0 2px 6px rgba(0,0,0,.28);transition:.25s}
.field:focus{border-color:rgba(160,190,255,.85);background:rgba(255,255,255,.11);box-shadow:inset 0 2px 6px rgba(0,0,0,.25),0 0 0 4px rgba(110,150,255,.22)}
textarea.field{resize:vertical;min-height:84px;line-height:1.45}
select.field{appearance:none;width:auto;padding-right:38px;cursor:pointer;
  background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='12' height='8'><path d='M1 1l5 5 5-5' fill='none' stroke='white' stroke-width='1.8' stroke-linecap='round'/></svg>");
  background-repeat:no-repeat;background-position:right 14px center}
option{color:#111}
::placeholder{color:rgba(240,244,255,.55)}
.row{display:flex;flex-wrap:wrap;gap:8px 28px;align-items:flex-end}
.inl{display:flex;gap:10px}
.inl .field{flex:1}

.seg{display:inline-flex;padding:4px;border-radius:999px;background:rgba(255,255,255,.07);
  border:1px solid rgba(255,255,255,.16);box-shadow:inset 0 2px 5px rgba(0,0,0,.28);transition:opacity .3s}
.seg button{all:unset;cursor:pointer;padding:8px 16px;border-radius:999px;color:var(--muted);font-size:14px;transition:.25s}
.seg button:focus-visible,.btn:focus-visible,.primary:focus-visible{outline:2px solid #9bbcff;outline-offset:2px}
.seg button.on{color:#fff;background:linear-gradient(180deg,rgba(255,255,255,.36),rgba(255,255,255,.14));
  box-shadow:0 4px 14px rgba(0,0,0,.28),inset 0 1px 0 rgba(255,255,255,.65)}

.tg{display:inline-flex;align-items:center;gap:10px;cursor:pointer;color:var(--muted);font-size:14px;margin-top:14px}
.tg input{display:none}
.tg i{width:46px;height:27px;border-radius:999px;position:relative;transition:.3s;flex:none;
  background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.24);box-shadow:inset 0 2px 5px rgba(0,0,0,.3)}
.tg i::after{content:"";position:absolute;top:2px;left:2px;width:21px;height:21px;border-radius:50%;
  background:linear-gradient(#fff,#dfe6ff);box-shadow:0 3px 8px rgba(0,0,0,.4);transition:.3s}
.tg input:checked+i{background:linear-gradient(135deg,#6ea1ff,#a07bff);border-color:rgba(255,255,255,.4)}
.tg input:checked+i::after{left:21px}
.tg input:checked~span{color:#fff}

.btn{all:unset;cursor:pointer;padding:12px 18px;border-radius:18px;font-size:14px;white-space:nowrap;
  background:linear-gradient(180deg,rgba(255,255,255,.22),rgba(255,255,255,.08));
  border:1px solid rgba(255,255,255,.22);box-shadow:inset 0 1px 0 rgba(255,255,255,.45);transition:.2s}
.btn:hover{background:linear-gradient(180deg,rgba(255,255,255,.32),rgba(255,255,255,.14))}
.btn:active{transform:scale(.97)}
.primary{all:unset;box-sizing:border-box;cursor:pointer;display:block;width:100%;text-align:center;margin-top:24px;
  padding:17px;border-radius:22px;font-size:17px;font-weight:620;letter-spacing:.01em;color:#fff;position:relative;overflow:hidden;
  background:linear-gradient(135deg,rgba(100,150,255,.95),rgba(160,110,255,.95) 55%,rgba(255,110,180,.92));
  border:1px solid rgba(255,255,255,.45);
  box-shadow:0 14px 34px rgba(120,110,255,.50),inset 0 1px 0 rgba(255,255,255,.75),inset 0 -8px 18px rgba(255,255,255,.10);
  transition:transform .15s,filter .2s,box-shadow .2s}
.primary:hover{filter:brightness(1.1) saturate(1.1);box-shadow:0 18px 42px rgba(130,120,255,.65),inset 0 1px 0 rgba(255,255,255,.8)}
.primary:active{transform:scale(.985)}
.primary[disabled]{filter:grayscale(.55) brightness(.8);cursor:default;transform:none}

.bar{height:14px;margin-top:22px;border-radius:999px;overflow:hidden;background:rgba(255,255,255,.08);
  border:1px solid rgba(255,255,255,.16);box-shadow:inset 0 2px 5px rgba(0,0,0,.35)}
#fill{height:100%;width:0;border-radius:inherit;transition:width .35s ease;
  background:linear-gradient(90deg,#6ea1ff,#b28bff,#ff7eb6);background-size:200% 100%;box-shadow:0 0 20px rgba(150,140,255,.75)}
.run #fill{animation:shine 1.8s linear infinite}
@keyframes shine{to{background-position:-200% 0}}
.stat{display:flex;justify-content:space-between;gap:12px;margin-top:9px;font-size:14px;color:var(--muted);min-height:20px}
.stat b{color:#fff;font-weight:600}
.ok{color:#8ff0c0!important}.ko{color:#ffb1b1!important}

details{margin-top:14px}
summary{cursor:pointer;color:var(--muted);font-size:13px;user-select:none}
pre{margin:8px 0 0;max-height:170px;overflow:auto;padding:12px 14px;border-radius:16px;font:12px/1.5 Consolas,ui-monospace,monospace;
  white-space:pre-wrap;word-break:break-all;background:rgba(0,0,0,.28);border:1px solid rgba(255,255,255,.12);color:rgba(235,240,255,.85)}
footer{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:16px;padding-top:14px;
  border-top:1px solid rgba(255,255,255,.12);font-size:12px;color:var(--muted)}
.link{all:unset;cursor:pointer;color:#bcd1ff;font-size:13px}.link:hover{text-decoration:underline}
.hint{font-size:12px;color:var(--muted);margin:6px 2px 0}
@media (max-width:560px){.card{padding:22px 18px}h1{font-size:23px}}
</style>
</head>
<body>
<div class="bg"></div><div class="blob b1"></div><div class="blob b2"></div><div class="blob b3"></div>
<div class="wrap"><main class="card glass" id="card">
  <header>
    <div class="logo"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0l-5-5m5 5l5-5"/><path d="M4 19h16"/></svg></div>
    <div><h1>Scarica Video</h1><p class="muted">YouTube e migliaia di altri siti. Incolla il link e premi Scarica.</p></div>
  </header>

  <span class="lbl">Link</span>
  <textarea id="urls" class="field" placeholder="https://www.youtube.com/watch?v=...   (un link per riga)" spellcheck="false"></textarea>

  <div class="row">
    <div><span class="lbl">Formato</span>
      <div class="seg" id="fmt"><button data-v="video" class="on">Video</button><button data-v="audio">Solo audio MP3</button></div></div>
    <div id="qgroup"><span class="lbl">Qualità massima</span>
      <div class="seg" id="qual"><button data-v="" class="on">Max</button><button data-v="1080">1080p</button><button data-v="720">720p</button><button data-v="480">480p</button><button data-v="360">360p</button></div></div>
  </div>

  <div class="row" style="gap:6px 30px">
    <label class="tg"><input type="checkbox" id="pl"><i></i><span>Intera playlist</span></label>
    <label class="tg"><input type="checkbox" id="sniff" checked><i></i><span>Ricerca approfondita sui siti difficili</span></label>
  </div>

  <span class="lbl">Cartella di destinazione</span>
  <div class="inl">
    <input id="out" class="field" spellcheck="false">
    <button class="btn" id="browse">Sfoglia</button>
    <button class="btn" id="open">Apri</button>
  </div>

  <span class="lbl">Cookie dal browser (per video che richiedono l'accesso)</span>
  <select id="br" class="field">
    <option value="">Nessuno</option><option value="firefox">Firefox (consigliato)</option><option value="file">File cookies.txt</option><option value="chrome">Chrome</option><option value="edge">Edge</option><option value="brave">Brave</option>
  </select>
  <div class="inl" id="ckrow" style="display:none;margin-top:8px">
    <input id="ck" class="field" placeholder="Percorso del file cookies.txt" spellcheck="false">
    <button class="btn" id="ckb">Sfoglia</button>
  </div>
  <p class="hint">Serve per video riservati, con limiti d'età o quando YouTube chiede di dimostrare di non essere un robot. Chrome, Edge e Brave su Windows spesso non permettono di leggere i cookie: usa Firefox oppure esporta un file cookies.txt con l'estensione "Get cookies.txt LOCALLY".</p>

  <button class="primary" id="go">Scarica</button>

  <div id="prog"><div class="bar"><div id="fill"></div></div>
    <div class="stat"><span id="stxt">Pronto.</span><b id="spct"></b></div></div>

  <details><summary>Dettagli</summary><pre id="log"></pre></details>

  <footer><button class="link" id="upd">Aggiorna yt-dlp</button><span>I contenuti con DRM (Netflix, Prime, Disney+) non sono scaricabili.</span></footer>
</main></div>

<script>
const T="__TOKEN__", $=id=>document.getElementById(id);
$("out").value=__OUT__;
async function api(path,body){
  const r=await fetch(path,{method:body?"POST":"GET",headers:{"X-Token":T,"Content-Type":"application/json"},body:body?JSON.stringify(body):undefined});
  return r.json();
}
let fmt="video",qual="",seen=0;
function seg(id,cb){$(id).addEventListener("click",e=>{const b=e.target.closest("button");if(!b)return;
  [...$(id).children].forEach(x=>x.classList.toggle("on",x===b));cb(b.dataset.v)})}
seg("fmt",v=>{fmt=v;$("qual").style.opacity=v==="audio"?.35:1;$("qual").style.pointerEvents=v==="audio"?"none":""});
seg("qual",v=>qual=v);

$("go").onclick=async()=>{
  const r=await api("/api/start",{urls:$("urls").value,format:fmt,quality:qual,playlist:$("pl").checked,
    sniff:$("sniff").checked,browser:$("br").value,cookies:$("ck").value,out:$("out").value});
  if(r.error){setStat(r.error,"ko")}
};
$("browse").onclick=async()=>{const r=await api("/api/browse",{start:$("out").value});if(r.path)$("out").value=r.path;else if(r.error)setStat(r.error,"ko")};
$("br").onchange=()=>{$("ckrow").style.display=$("br").value==="file"?"":"none"};
$("ckb").onclick=async()=>{const r=await api("/api/browse",{kind:"file",start:$("ck").value});if(r.path)$("ck").value=r.path};
$("open").onclick=()=>api("/api/open",{path:$("out").value});
$("upd").onclick=()=>api("/api/update",{});
function setStat(t,cls){const e=$("stxt");e.textContent=t;e.className=cls||""}

async function tick(){
  try{
    const s=await api("/api/state?since="+seen);
    seen=s.n;
    if(s.log.length){const l=$("log");l.textContent+=s.log.join("\n")+"\n";l.scrollTop=l.scrollHeight}
    $("prog").classList.toggle("run",s.running);
    $("go").disabled=s.running;$("upd").style.opacity=s.running?.4:1;
    $("fill").style.width=Math.max(0,Math.min(100,s.pct))+"%";
    $("spct").textContent=s.running&&s.pct?Math.round(s.pct)+"%":"";
    if(s.running||!s.done){ if(s.running||s.text!=="Pronto.")setStat(s.text,"") }
    else setStat(s.text,s.done.err?"ko":"ok");
  }catch(e){}
  setTimeout(tick,500);
}
tick();
$("card").addEventListener("pointermove",e=>{const r=$("card").getBoundingClientRect();
  $("card").style.setProperty("--mx",(e.clientX-r.left)+"px");$("card").style.setProperty("--my",(e.clientY-r.top)+"px")});
addEventListener("pagehide",()=>navigator.sendBeacon("/api/bye?t="+T,"x"));
</script>
</body></html>
"""


class Stato:
    """Stato condiviso tra il server locale e il thread di download."""
    def __init__(self):
        import threading
        self.lock = threading.Lock()
        self.log, self.pct, self.text = [], 0.0, "Pronto."
        self.running, self.done = False, None
        self.seen, self.last_seen, self.bye = False, 0.0, None

    def add(self, m):
        with self.lock:
            self.log.extend(str(m).strip("\n").split("\n"))


def cartella_predefinita():
    return str(Path.home() / "Downloads" / "Video")


def scegli_percorso(iniziale, file=False):
    """Finestra di scelta cartella o file (tkinter in un processo a parte)."""
    ini = iniziale if iniziale and Path(iniziale).exists() else str(Path.home())
    ini = ini if Path(ini).is_dir() else str(Path(ini).parent)
    funz = ("askopenfilename(initialdir=%r,filetypes=[('cookies.txt','*.txt'),('Tutti i file','*.*')])"
            if file else "askdirectory(initialdir=%r)") % ini
    codice = (
        "import tkinter as tk\nfrom tkinter import filedialog\n"
        "r=tk.Tk();r.withdraw();r.attributes('-topmost',True)\n"
        "print(filedialog." + funz + " or '')"
    )
    r = subprocess.run([PYEXE, "-c", codice], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       creationflags=0x08000000 if os.name == "nt" else 0)
    return r.stdout.strip()


def apri_percorso(p):
    Path(p).mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(p)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


def apri_finestra(url):
    """Apre l'interfaccia come finestra 'app' di Edge/Chrome (senza barra indirizzi); ripiego: browser predefinito."""
    cands = []
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands += [os.path.join(base, r"Microsoft\Edge\Application\msedge.exe"),
                          os.path.join(base, r"Google\Chrome\Application\chrome.exe")]
    elif sys.platform == "darwin":
        cands += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    else:
        cands += [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "msedge")]
    for c in cands:
        if c and os.path.exists(c):
            try:
                subprocess.Popen([c, f"--app={url}", "--window-size=900,880"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except Exception:
                pass
    import webbrowser
    webbrowser.open(url)


def gui_web():
    import json
    import secrets
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlparse

    st = Stato()
    token = secrets.token_urlsafe(18)

    def worker(urls, a):
        def prog(p, t):
            with st.lock:
                st.pct, st.text = p, t
        try:
            st.add("Controllo componenti...")
            yt = ensure_ytdlp()
            ok, err = download(yt, urls, a, log=st.add, on_progress=prog)
            with st.lock:
                st.done = {"ok": ok, "total": len(urls), "err": len(err)}
                st.pct = 100 if ok else 0
                st.text = f"Fatto: {ok}/{len(urls)} scaricati." + (" Se un sito non va prova 'Aggiorna yt-dlp'." if err else "")
        except Exception as e:
            st.add(f"ERRORE: {e}")
            with st.lock:
                st.done = {"ok": 0, "total": len(urls), "err": 1}
                st.pct, st.text = 0, f"Errore: {e}"
        finally:
            with st.lock:
                st.running = False

    def api_start(d):
        urls = []
        for u in str(d.get("urls", "")).splitlines():
            u = u.strip()
            if u:
                urls.append(u if re.match(r"^https?://", u, re.I) else "https://" + u)
        if not urls:
            return {"error": "Incolla almeno un link."}
        with st.lock:
            if st.running:
                return {"error": "C'è già un'operazione in corso."}
            st.running, st.done, st.pct, st.text = True, None, 0.0, "Avvio..."
        q = str(d.get("quality") or "")
        a = argparse.Namespace(
            out=str(d.get("out") or "").strip() or cartella_predefinita(),
            quality=int(q) if q.isdigit() else None,
            audio=d.get("format") == "audio",
            playlist=bool(d.get("playlist")),
            browser=None if d.get("browser") in (None, "", "file") else d.get("browser"),
            cookies=(str(d.get("cookies") or "").strip() or None) if d.get("browser") == "file" else None,
            sniff=bool(d.get("sniff", True)),
        )
        threading.Thread(target=worker, args=(urls, a), daemon=True).start()
        return {"ok": True}

    def api_update():
        with st.lock:
            if st.running:
                return {"error": "C'è già un'operazione in corso."}
            st.running, st.text = True, "Aggiorno yt-dlp..."

        def run():
            try:
                st.add("Aggiorno yt-dlp...")
                update_ytdlp()
                st.add("yt-dlp aggiornato. Chiudi e riapri il programma per usare la nuova versione.")
                with st.lock:
                    st.text, st.done = "yt-dlp aggiornato: riapri il programma.", {"ok": 1, "total": 1, "err": 0}
            except Exception as e:
                st.add(f"Aggiornamento non riuscito: {e}")
                with st.lock:
                    st.text, st.done = "Aggiornamento non riuscito.", {"ok": 0, "total": 1, "err": 1}
            finally:
                with st.lock:
                    st.running = False
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def api_state(since):
        with st.lock:
            st.seen, st.last_seen = True, time.time()
            return {"log": st.log[since:], "n": len(st.log), "pct": st.pct, "text": st.text,
                    "running": st.running, "done": st.done}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _auth(self, qs):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            tok = self.headers.get("X-Token") or (qs.get("t") or [""])[0]
            return host in ("127.0.0.1", "localhost") and secrets.compare_digest(tok.encode(), token.encode())

        def _handle(self, metodo):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if not self._auth(qs):
                return self._send(403, '{"error":"non autorizzato"}')
            body = {}
            if metodo == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    body = json.loads(raw or b"{}")
                except Exception:
                    body = {}
            try:
                if u.path == "/":
                    page = PAGINA.replace("__TOKEN__", token).replace("__OUT__", json.dumps(cartella_predefinita()))
                    return self._send(200, page, "text/html")
                if u.path == "/api/state":
                    res = api_state(int((qs.get("since") or ["0"])[0]))
                elif u.path == "/api/start":
                    res = api_start(body)
                elif u.path == "/api/update":
                    res = api_update()
                elif u.path == "/api/browse":
                    p = scegli_percorso(str(body.get("start") or ""), body.get("kind") == "file")
                    res = {"path": p} if p else {}
                elif u.path == "/api/open":
                    apri_percorso(str(body.get("path") or cartella_predefinita()))
                    res = {"ok": True}
                elif u.path == "/api/bye":
                    with st.lock:
                        st.bye = time.time()
                    res = {"ok": True}
                else:
                    return self._send(404, "{}")
            except Exception as e:
                res = {"error": str(e)}
            self._send(200, json.dumps(res))

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    url = f"http://127.0.0.1:{srv.server_address[1]}/?t={token}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    apri_finestra(url)

    # il programma termina quando la finestra viene chiusa (a download finito)
    t0 = time.time()
    while True:
        time.sleep(1)
        now = time.time()
        with st.lock:
            if st.running:
                continue
            if not st.seen:
                if now - t0 > 60:
                    break
                continue
            if st.bye and now - st.bye > 3 and st.last_seen < st.bye:
                break
            if now - st.last_seen > 180:
                break
    srv.shutdown()


def leggi_url(args):
    urls = list(args.url)
    if args.file:
        with open(args.file, encoding="utf-8") as f:
            urls += [r.strip() for r in f if r.strip() and not r.startswith("#")]
    return urls


def main():
    ap = argparse.ArgumentParser(description="Scarica video da un URL (yt-dlp).")
    ap.add_argument("url", nargs="*", help="uno o piu' URL")
    ap.add_argument("-f", "--file", help="file di testo con un URL per riga")
    ap.add_argument("-o", "--out", default=str(Path.home() / "Downloads" / "Video"),
                    help="cartella di destinazione (default: Downloads/Video)")
    ap.add_argument("-q", "--quality", type=int, metavar="ALTEZZA",
                    help="altezza massima, es. 1080, 720, 480")
    ap.add_argument("-a", "--audio", action="store_true", help="solo audio in MP3")
    ap.add_argument("-p", "--playlist", action="store_true", help="scarica l'intera playlist")
    ap.add_argument("--browser", help="prendi i cookie da: chrome, firefox, edge, brave...")
    ap.add_argument("--cookies", help="file cookies.txt")
    ap.add_argument("--aggiorna", action="store_true", help="aggiorna yt-dlp ed esci")
    ap.add_argument("--no-sniff", dest="sniff", action="store_false",
                    help="non usare il browser nascosto come ultimo tentativo")
    ap.add_argument("--tk", action="store_true", help="usa la semplice finestra tkinter invece dell'interfaccia liquid glass")
    ap.add_argument("--cli", action="store_true", help="senza URL: chiede l'URL da terminale invece di aprire la finestra")
    args = ap.parse_args()

    if args.aggiorna:
        update_ytdlp()
        return 0

    senza_url = not args.url and not args.file
    if senza_url and not args.cli:
        (gui_tk if args.tk else gui_web)()
        return 0

    yt_dlp = ensure_ytdlp()

    if senza_url:
        print("Incolla l'URL del video (Invio vuoto per uscire).")
        while True:
            url = input("URL> ").strip()
            if not url:
                break
            download(yt_dlp, [url], args)
            print(f"\nSalvato in: {args.out}")
        return 0

    urls = leggi_url(args)
    ok, errori = download(yt_dlp, urls, args)

    # se qualcosa e' fallito, prova una volta ad aggiornare yt-dlp (i siti cambiano spesso)
    if errori and not os.environ.get(RETRY_FLAG) and not getattr(sys, "frozen", False):
        try:
            update_ytdlp()
            env = dict(os.environ, **{RETRY_FLAG: "1"})
            nuovi = [u for u, _ in errori]
            print("\nRiprovo con yt-dlp aggiornato...")
            return subprocess.call(
                [sys.executable, os.path.abspath(__file__), *nuovi,
                 "-o", args.out]
                + (["-q", str(args.quality)] if args.quality else [])
                + (["-a"] if args.audio else [])
                + (["-p"] if args.playlist else [])
                + ([] if args.sniff else ["--no-sniff"])
                + (["--browser", args.browser] if args.browser else [])
                + (["--cookies", args.cookies] if args.cookies else []),
                env=env,
            )
        except Exception as e:
            print(f"Aggiornamento non riuscito: {e}")

    print(f"\nFatto: {ok}/{len(urls)} scaricati in {args.out}")
    return 0 if not errori else 1


if __name__ == "__main__":
    try:
        code = main()
    except KeyboardInterrupt:
        print("\nInterrotto.")
        code = 130
    sys.exit(code)
