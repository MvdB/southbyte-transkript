# southbyte-transkript

**Wer hat was gesagt.** Aufnahme hochladen, Sprecher trennen, Protokoll lesen.
Zwei Container: einer mit den beiden Modellen auf der GPU, einer mit der
Oberfläche. Läuft mit Docker Compose auf einem Rechner mit NVIDIA-GPU oder
unter Kubernetes auf einem GPU-Häppchen (MIG).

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
5. **Oder an ein Sprachmodell geben,** das daraus Protokoll oder
   Zusammenfassung schreibt: Open WebUI schickt angehängte Aufnahmen und
   Diktate selbst hin, Claude Code und andere MCP-Clients bekommen zwei
   Werkzeuge ([Anbinden](docs/anbindung.md)).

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
| 30-min-Hörspiel, 8 erkannte Stimmen, 269 Beiträge | Zeitachse nach 5 s, ganzer Text nach 100 s |

**Was es nicht kann:**

- keine Anmeldung und keine Benutzerverwaltung, siehe unten;
- keine Live-Mitschrift, nur fertige Dateien;
- Sprecher über Aufnahmen hinweg wiedererkennen oder selbst benennen;
- sehr kurze Beiträge zuverlässig schreiben: Ein einzelnes „Gut." wird ohne
  Umgebung schon mal zu „Good.". In der Vierer-Besprechung findet die
  Diarisierung drei statt vier Sprecher.

## Starten

Voraussetzungen: Linux mit NVIDIA-GPU ab Ampere und Treiber ab 580 (CUDA 13),
rund 9 GB GPU-Speicher für eine Zwei-Stunden-Aufnahme (14 GB für die
vorgegebenen 4 h), Docker mit dem NVIDIA Container Toolkit und rund 10 GB
Platte (Image 7,6 GB, Modelle 2 GB). Die Modelle stecken nicht in den Images;
`hf` kommt mit `pipx install huggingface_hub`:

```bash
git clone https://github.com/MvdB/southbyte-transkript && cd southbyte-transkript
hf download nvidia/Nemotron-3-Diarization --revision 52a432672732425e4c19765b9fec9b5810e6f4ba \
  --local-dir ~/hf_models/nvidia--Nemotron-3-Diarization
hf download Reson8/Rumble-2-Flash --revision 95bd5f9133a2398e5e48a98c089fe48e122bde97 \
  --local-dir ~/hf_models/Reson8--Rumble-2-Flash

docker compose up -d            # zieht die signierten Images
```

Danach <http://127.0.0.1:8030>, beenden mit `docker compose down`
(`down -v` löscht auch liegengebliebene Aufnahmen). Selbst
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
  GPU-Bedarf; dort lädt der Container die Modelle beim ersten Start selbst in
  seinen Speicher, ein Hugging-Face-Token ist optional.
- **Open WebUI, Claude Code:** `API_SCHLUESSEL` schaltet die Schnittstelle
  `/v1/audio/transcriptions` ein; Einrichtung in [docs/anbindung.md](docs/anbindung.md).
- **Eigenes Erscheinungsbild** (Name, Farben, Logo): [`themen/`](themen/README.md).

Alle Einstellungen gehen über die Umgebung oder eine `.env`-Datei neben
`compose.yaml`:

| Umgebungswert | Vorgabe | Wirkung |
|---|---|---|
| `WEB_BIND`, `WEB_PORT` | `127.0.0.1`, `8030` | wo die Oberfläche erreichbar ist |
| `VERSION` | `0.3.0` | welche Version der Images compose zieht |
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
| `SPRACHEN_ERLAUBT` | leer (alle) | z. B. `de,en`; jede andere erkannte Sprache gilt als Fehlgriff (im Kubernetes-Beispiel gesetzt) |
| `API_SCHLUESSEL` | leer (aus) | schaltet `/v1/audio/transcriptions` für Open WebUI und den MCP-Server ein; mindestens 32 Zeichen |
| `GLEICHZEITIG_API` | `2` | Anfragen über `/v1` zugleich; darüber 503 |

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
- **Über Open WebUI oder Claude Code** landet das Transkript im Kontext des
  Sprachmodells, bei einem Cloud-Modell also außerhalb des Rechners; Open
  WebUI behält angehängte Aufnahmen, bis man sie dort löscht.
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
Images und haben eigene Lizenzen. Die Images enthalten Fremdsoftware unter
deren Lizenzen, u. a. PyTorch (BSD-3-Clause), NeMo und transformers
(Apache-2.0), ffmpeg aus Debian (GPL/LGPL, Quellen bei Debian) und die
CUDA-Bibliotheken als `nvidia-*`-Pakete von PyPI (NVIDIA-Lizenz), im
MCP-Image das MCP-SDK (MIT); die vollständige Liste steht in der SBOM jedes
Images. Open WebUI gehört nicht dazu und hat eine eigene Lizenz.

| Modell | Lizenz |
|---|---|
| [nvidia/Nemotron-3-Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) | openmdw-1.1, auch kommerziell |
| [Reson8/Rumble-2-Flash](https://huggingface.co/Reson8/Rumble-2-Flash) | apache-2.0 |

Zum Weiterentwickeln:

- **Images:** Ein Versions-Tag `v*` baut alle drei (kombi, web, mcp) für
  amd64 und arm64, scannt sie und signiert sie
  ([`images.yml`](.github/workflows/images.yml)).
- **Abhängigkeiten:** Jedes Python-Paket steht mit Prüfsumme in einer
  Lockdatei. `web/requirements.txt` und `mcp/requirements.txt` erneuert Dependabot;
  `kombi/requirements.txt` gilt für amd64 und arm64 zugleich und wird von Hand
  mit uv erzeugt, der Befehl steht in `kombi/requirements.in`.
- **Prüfen:** [`pruefung/sicherheit.py`](pruefung/sicherheit.py) gegen die
  laufende Oberfläche, bei jedem PR ohne GPU (`--ohne-modelle`), lokal mit
  Modellen; [`pruefung/mcp_pruefung.py`](pruefung/mcp_pruefung.py) im
  MCP-Image. Die CI fährt dazu `ruff check .`, `shellcheck` auf die
  Startskripte, `zizmor` auf die Workflows und `kubectl kustomize k8s`. Nach
  Änderungen am Code die Messungen aus [`eval/`](eval/README.md) wiederholen;
  dieselben Zahlen heißen: nichts kaputt gemacht.
- **Nemotron-3.5-Transcribe statt Diarisierung + Rumble:** ein einziges
  Modell für Sprecher und Text, mit eigener Oberfläche daneben und
  Vergleichsmessung, liegt auf dem Branch
  [`nemotron-3.5-transcribe`](https://github.com/MvdB/southbyte-transkript/tree/nemotron-3.5-transcribe).
  Es braucht rund 45 GB GPU-Speicher und ist deshalb nicht die Vorgabe.

Built by [southbyte](https://southbyte.de).
