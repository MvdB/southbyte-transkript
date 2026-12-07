# southbyte-transkript

**Wer hat was gesagt.** Aufnahme hochladen, Sprecher trennen, Protokoll lesen.
Zwei Container: einer mit den beiden Modellen auf der GPU, einer mit der
Oberfläche. Läuft mit Docker Compose auf einem Rechner mit NVIDIA-GPU oder
unter Kubernetes auf einem GPU-Häppchen (MIG). Wahlweise übernimmt ein
einziges großes Modell Sprecher und Text (Weg B, siehe unten).

## Was es kann

1. Audiodatei hochladen: WAV, MP3, M4A, FLAC, OGG oder WebM, bis 200 MB und
   4 Stunden.
2. **Zuerst die Diarisierung** mit Nemotron-3-Diarization: wer spricht wann.
   Die Zeitachse steht nach Sekunden.
3. **Dann je Sprecherbeitrag der Text** mit Rumble-2-Flash. Das Protokoll
   füllt sich Zeile für Zeile, während man schon auf die Zeitachse klicken
   kann.
4. Sprecher benennen und das Protokoll herunterladen als TXT, Markdown, SRT
   oder JSON.

Die Sprache erkennt Rumble je Beitrag selbst, auch wenn eine Besprechung
zwischen Deutsch und Englisch wechselt. Kurze Beiträge unter 2 s übernehmen
die Sprache ihres Sprechers, weil ein einzelnes „Ja." keinen Anhalt gibt.
Aufeinanderfolgende Beiträge desselben Sprechers werden zu einem, solange
niemand anderes dazwischen spricht, auch über lange Pausen. Die ASR hört davon
nur die gesprochenen Abschnitte, die Zeitachse zeigt sie einzeln.

Gemessen am 06.12.2026 Ende zu Ende über die Oberfläche, auf synthetischen
Szenen und einer echten Aufnahme (Einzelheiten und Vorbehalte in
[`eval/`](eval/README.md)):

| Messung | Ergebnis |
|---|---|
| Diarisierung, DER streng (collar 0, Überlappung zählt), 4 deutsche Szenen | 13,9 % |
| Text, WER, 3 deutsche Szenen | 0,123 |
| Text, WER, Szene mit Überlappung | 0,054 |
| Sprache richtig erkannt, 2 deutsch-englische Szenen | 16 von 16 mit `SPRACHEN_ERLAUBT=de,en`, sonst 15 von 16 |
| 30-min-Hörspiel, 8 erkannte Stimmen, 294 Beiträge | Zeitachse nach 5 s, ganzer Text nach 92 s |

**Was es nicht kann:**

- keine Anmeldung und keine Benutzerverwaltung, siehe unten;
- keine Live-Mitschrift, nur fertige Dateien;
- Sprecher über Aufnahmen hinweg wiedererkennen oder selbst benennen;
- sehr kurze Beiträge zuverlässig schreiben: Ein einzelnes „Gut." wird ohne
  Umgebung schon mal zu „Good.". In der Vierer-Besprechung findet die
  Diarisierung drei statt vier Sprecher.

## Starten

Voraussetzungen: Linux mit NVIDIA-GPU (rund 9 GB GPU-Speicher für eine
Zwei-Stunden-Aufnahme), Docker mit dem NVIDIA Container Toolkit und rund 2 GB
Platz für die Modelle. Die Modelle stecken nicht in den Images; `hf` kommt
mit `pip install huggingface_hub`:

```bash
hf download nvidia/Nemotron-3-Diarization --revision 52a432672732425e4c19765b9fec9b5810e6f4ba \
  --local-dir ~/hf_models/nvidia--Nemotron-3-Diarization
hf download Reson8/Rumble-2-Flash --revision 95bd5f9133a2398e5e48a98c089fe48e122bde97 \
  --local-dir ~/hf_models/Reson8--Rumble-2-Flash

docker compose up -d            # zieht die signierten Images
```

Danach <http://127.0.0.1:8030>, beenden mit `docker compose down`. Selbst
bauen statt ziehen: `docker compose up -d --build`. Die Revisionen sind die
getesteten; die Diarisierung lädt ihre Modelldatei nur mit passender
Prüfsumme.

- **Nur dieser Rechner:** Die Oberfläche hört auf `127.0.0.1`. Fürs Netz
  `WEB_BIND=0.0.0.0` setzen, aber nur in einem vertrauenswürdigen Netz, siehe
  [SECURITY.md](SECURITY.md).
- **Modellspeicher woanders:** `HF_MODELS_DIR`. Ist er nur für eine Gruppe
  lesbar, deren Nummer als `MODELLE_GID` setzen; der Container läuft nicht als
  root.
- **Kubernetes:** [`k8s/`](k8s/README.md), mit Signaturprüfung und
  GPU-Bedarf.
- **Weg B, ein Modell für alles:** Nemotron-3.5-Transcribe liefert Sprecher und
  Text in einem Durchgang. Es braucht eine Blackwell-GPU mit rund 45 GB freiem
  Speicher, nimmt Aufnahmen bis 1 h, und sein Image baut lokal (rund 27 GB).
  Sprecher trennt es so gut wie Weg A, den Text schreibt es im Mittel genauer,
  bei schnellen Wechseln landen aber einzelne Sätze beim falschen Sprecher; die
  Zeitachse kommt erst am Ende. Vergleich in
  [`eval/`](eval/README.md#weg-a-gegen-weg-b).

  ```bash
  hf download nvidia/NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-NVFP4 --revision 66c6adc4020179567074d0399cda2a4eeb2bb347 \
    --local-dir ~/hf_models/nvidia--NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-NVFP4
  docker compose -f compose.yaml -f compose.transcribe.yaml up -d --build
  ```
- **Eigenes Erscheinungsbild** (Name, Farben, Logo): [`themen/`](themen/README.md).

Alle Einstellungen gehen über die Umgebung oder eine `.env`-Datei neben
`compose.yaml`:

| Umgebungswert | Vorgabe | Wirkung |
|---|---|---|
| `WEB_BIND`, `WEB_PORT` | `127.0.0.1`, `8030` | wo die Oberfläche erreichbar ist |
| `HF_MODELS_DIR` | `$HOME/hf_models` | Modellspeicher |
| `MODELL_SHA256` | die der getesteten Datei | Prüfsumme der Diarisierungs-`.nemo`; leer schaltet die Prüfung ab |
| `MODELLE_GID` | `10001` | Gruppe, die den Modellspeicher lesen darf |
| `THEME`, `THEMEN_PFAD` | `southbyte`, `./themen` | Erscheinungsbild |
| `MAX_MB` | `200` | größere Uploads werden mit 413 abgewiesen |
| `MAX_DAUER_S` | `14400` | längere Aufnahmen werden mit 413 abgewiesen |
| `AUFBEWAHRUNG_H` | `6` | danach löscht die Oberfläche liegengebliebene Aufnahmen |
| `ABLAGE_MAX_MB` | `2000` | alle gleichzeitig liegenden Aufnahmen zusammen (gut 110 MB je Stunde); darüber 503 |
| `GLEICHZEITIG`, `GLEICHZEITIG_TEXT` | `3`, `4` | Diarisierungen und Transkript-Anfragen zugleich; darüber 503 |
| `MAX_LUECKE_S` | `2.0` | Pausen bis hierhin hört die ASR innerhalb eines Beitrags mit, längere schneidet sie heraus |
| `AUTO_MIN_S` | `2.0` | ab dieser Länge erkennt Rumble die Sprache eines Beitrags selbst |
| `SPRACHE_VORGABE` | `de` | Sprache, bevor irgendetwas erkannt ist |
| `SPRACHEN_ERLAUBT` | leer | z. B. `de,en`; jede andere erkannte Sprache gilt als Fehlgriff |

## Worauf man achten muss

- **Keine Anmeldung.** Wer die Oberfläche erreicht, darf sie nutzen. Das
  passt nur in ein vertrauenswürdiges Netz; ins Internet nur mit Anmeldung und
  einer Grenze je Client davor. Was trotzdem schützt, steht in
  [SECURITY.md](SECURITY.md).
- **Aufnahmen bleiben nicht liegen.** Der Server behält die Aufnahme als
  WAV, bis das Protokoll steht, spätestens `AUFBEWAHRUNG_H` Stunden. Texte
  speichert er nicht, Namen und das fertige Protokoll entstehen im Browser.
  Eine Fußzeile mit Datenschutzhinweis sollte deshalb nicht sagen, die
  Verarbeitung laufe „auf diesem Rechner" — sie läuft auf dem Server.
- **Der erste Aufruf lädt die Modelle** (rund 9 s), danach geht es sofort.
- **Last:** Die Modelle rechnen eine Aufnahme nach der anderen. Sind alle
  Plätze belegt, gibt es 503: Beim Hochladen heißt das „gleich noch einmal",
  Transkript-Anfragen wiederholt die Oberfläche selbst.
- **Nur auf arm64 erprobt.** Gebaut und gemessen ist alles auf einem DGX
  Spark. Das amd64-Image baut die CI mit; ein Lauf auf amd64-Hardware und
  unter Kubernetes steht noch aus.

## Lizenz und Weiterentwicklung

Der Code steht unter [MIT](LICENSE). Sicherheitslücken bitte vertraulich
melden, siehe [SECURITY.md](SECURITY.md). Die Modelle stecken nicht in den
Images und haben eigene Lizenzen. In den Images stecken Fremdpakete unter
ihren eigenen Lizenzen: torch und die CUDA-Laufzeit als NVIDIA-Pakete von PyPI,
ffmpeg und die übrigen Systempakete aus Debian (Quellen dort); die SBOM jedes
Images listet sie.

| Modell | Lizenz |
|---|---|
| [nvidia/Nemotron-3-Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) | openmdw-1.1, auch kommerziell |
| [Reson8/Rumble-2-Flash](https://huggingface.co/Reson8/Rumble-2-Flash) | apache-2.0 |
| [nvidia/NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-NVFP4](https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Transcribe-30B-A4B-NVFP4) (Weg B) | openmdw-1.1, auch kommerziell |

Zum Weiterentwickeln:

- **Images:** Ein Versions-Tag `v*` baut beide für amd64 und arm64, scannt sie
  und signiert sie ([`images.yml`](.github/workflows/images.yml)).
- **Abhängigkeiten:** Jedes Python-Paket steht mit Prüfsumme in einer
  Lockdatei. `web/requirements.txt` erneuert Dependabot;
  `kombi/requirements.txt` gilt für amd64 und arm64 zugleich und wird von Hand
  mit uv erzeugt, der Befehl steht in `kombi/requirements.in`.
- **Prüfen:** [`pruefung/sicherheit.py`](pruefung/sicherheit.py) gegen die
  laufende Oberfläche, bei jedem PR ohne GPU (`--ohne-modelle`), lokal mit
  Modellen. Nach Änderungen am Code die Messungen aus [`eval/`](eval/README.md)
  wiederholen; dieselben Zahlen heißen: nichts kaputt gemacht.

Built by [southbyte](https://southbyte.de).
