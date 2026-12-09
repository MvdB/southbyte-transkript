# Anbinden: Open WebUI und Claude Code

Ein Sprachmodell bekommt das Transkript mit Sprechern und Zeiten und schreibt
daraus, was man braucht: Protokoll, Zusammenfassung, Aufgabenliste. Beide Wege
gehen über dieselbe Schnittstelle, `POST /v1/audio/transcriptions` in der Form
von OpenAI:

| Client | Weg |
|---|---|
| Open WebUI | sein eingebauter Transkriptionsdienst: angehängte Aufnahmen und Diktat gehen von selbst hin, ohne MCP |
| Claude Code, Claude Desktop, andere MCP-Clients | der MCP-Server `southbyte-transkript-mcp`, der Aufnahmen aus einem freigegebenen Ordner liest |

Ein MCP-Werkzeug in Open WebUI hilft nicht weiter: Es bekommt eine im Chat
angehängte Datei gar nicht zu sehen, nur Text, den das Modell schreibt.

## Schlüssel setzen

Ohne Schlüssel gibt es die Schnittstelle nicht (404). Mindestens 32 Zeichen:

```bash
echo "API_SCHLUESSEL=$(openssl rand -hex 32)" >> .env
docker compose up -d
```

Der Schlüssel gehört nur der Schnittstelle. Die Oberfläche bleibt, wie sie
ist; steht sie hinter einer Anmeldung (oauth2-proxy o. ä.), braucht `/v1` dort
eine Ausnahme. Kubernetes: [k8s/README.md](../k8s/README.md#open-webui-anbinden).

## Open WebUI

Im Admin-Bereich unter *Audio* oder per Umgebung, so wie im Teststapel
[`eval/anbindung/compose.yaml`](../eval/anbindung/compose.yaml):

```yaml
AUDIO_STT_ENGINE: openai
AUDIO_STT_OPENAI_API_BASE_URL: http://transkript-web:8030/v1
AUDIO_STT_OPENAI_API_KEY: <API_SCHLUESSEL>
AUDIO_STT_MODEL: southbyte-transkript
BYPASS_PYDUB_PREPROCESSING: "true"
RAG_FULL_CONTEXT: "true"
ENABLE_FORWARD_USER_INFO_HEADERS: "false"
```

Läuft Open WebUI auf demselben Rechner, tritt es dem Netz
`southbyte-transkript-anbindung` bei, das compose anlegt: Darin hängt nur die
Oberfläche, nicht der Modellcontainer, und der Verkehr verlässt den Rechner
nicht. Auf einem anderen Rechner gilt `http://<server>:8030/v1`, dafür
`WEB_BIND` setzen ([SECURITY.md](../SECURITY.md)).

Im Chat dann die Aufnahme anhängen und schreiben, was man haben will. Ein
Sprecher allein, also auch das Diktat übers Mikrofon, kommt als reiner Text
ohne Sprechermarke zurück.

Drei Einstellungen sind nötig, weil Open WebUI sonst Audio und Text verändert
(nachgelesen im Quelltext von 0.13.5, unverändert in 0.14.0):

| Einstellung | ohne sie |
|---|---|
| `BYPASS_PYDUB_PREPROCESSING=true` | WAV wird verlustbehaftet zu MP3, über 20 MB auf 32 kbit/s gepresst, ab rund 80 min in Stücke zerlegt, die gleichzeitig ankommen — jedes mit eigenen Sprechernummern, und die Plätze antworten mit 503 |
| `RAG_FULL_CONTEXT=true` | von Transkripten über 50 000 Zeichen (etwa ab einer Stunde Besprechung) sieht das Modell nur Auszüge |
| `ENABLE_FORWARD_USER_INFO_HEADERS=false` | Name, E-Mail und Rolle des Nutzers gingen mit jeder Aufnahme mit (das ist auch die Vorgabe) |

Geprüft am 09.12.2026 mit Open WebUI 0.13.5 und 0.14.0
([`eval/anbindung/durchstich.py`](../eval/anbindung/durchstich.py)): Eine
Besprechung mit vier Stimmen steht mit Zeit und drei erkannten Sprechern im
Dateiinhalt (1,8 s), das Diktat kommt als reiner Text, eine 30-min-Folge
(28,7 MB) geht in einer Anfrage durch, 269 Beiträge in 94 s. Ein Chat mit
einem Sprachmodell gehörte nicht zur Prüfung.

## Claude Code und andere MCP-Clients

Der MCP-Server läuft beim Client als eigenes Image über stdio, ohne offenen
Port. Er sieht nur den Ordner, den man einhängt, nur lesend:

```bash
claude mcp add transkript -e TRANSKRIPT_SCHLUESSEL=<API_SCHLUESSEL> -- \
  docker run -i --rm --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" --network host \
  -v "$HOME/Aufnahmen:/aufnahmen:ro" -v "$HOME/Protokolle:/protokolle" \
  -e TRANSKRIPT_URL=http://127.0.0.1:8030 -e TRANSKRIPT_SCHLUESSEL \
  -e AUFNAHMEN_WIRT="$HOME/Aufnahmen" -e PROTOKOLLE_WIRT="$HOME/Protokolle" \
  ghcr.io/mvdb/southbyte-transkript-mcp:0.3.0
```

`--network host` braucht es, weil die Oberfläche nur auf `127.0.0.1` hört;
läuft sie woanders, `TRANSKRIPT_URL` darauf setzen und `--network host`
weglassen. Der Schlüssel steht danach im Klartext in der Konfiguration von
Claude Code. Claude Desktop nimmt dieselben Angaben in
`claude_desktop_config.json` unter `mcpServers` (`command`, `args`, `env`).

| Werkzeug | Was es tut |
|---|---|
| `aufnahmen` | listet die Audiodateien im Ordner (bis drei Ebenen tief, höchstens 200) |
| `transkribieren` | liefert das Transkript, eine Zeile je Beitrag mit Zeit und Sprecher; legt es zusätzlich in `/protokolle` ab, falls eingehängt |

| Umgebung | Vorgabe | Wirkung |
|---|---|---|
| `TRANSKRIPT_URL` | `http://127.0.0.1:8030` | wo die Oberfläche läuft |
| `TRANSKRIPT_SCHLUESSEL` | — | derselbe Wert wie `API_SCHLUESSEL` |
| `AUFNAHMEN_WIRT`, `PROTOKOLLE_WIRT` | leer | wo die Ordner auf dem Rechner liegen; dann versteht und nennt das Werkzeug Pfade so, wie man sie kennt |
| `ANTWORT_MAX_ZEICHEN` | `60000` | längere Transkripte kommen gekürzt an, vollständig liegen sie in `/protokolle` |

Claude Code schneidet Werkzeugantworten über 25 000 Tokens ab; eine
zweistündige Besprechung liegt darüber. Deshalb kürzt das Werkzeug selbst an
einer Zeilengrenze und verweist auf die vollständige Datei. Es überschreibt
dort nichts (`besprechung.md`, `besprechung-2.md`, …).

Was jemand in der Aufnahme sagt, kann wie eine Anweisung klingen. Jede
Antwort sagt dem Modell deshalb, dass der Inhalt Daten sind, und keines der
Werkzeuge kann etwas löschen oder verändern.

Geprüft bei jedem PR mit [`pruefung/mcp_pruefung.py`](../pruefung/mcp_pruefung.py)
gegen einen nachgebauten Dienst (Pfade aus dem Ordner hinaus, Verweise,
Nicht-Audio, Kürzen, Schlüssel), und am 09.12.2026 einmal mit Claude Code
selbst: beide Werkzeuge aufgerufen, Transkript mit drei Sprechern, Datei
abgelegt.

## Die Schnittstelle

`POST /v1/audio/transcriptions`, `Authorization: Bearer <API_SCHLUESSEL>`,
multipart:

| Feld | |
|---|---|
| `file` | die Aufnahme, Formate und Grenzen wie in der Oberfläche |
| `language` | `de`, `en`, …; `auto` erkennt je Beitrag; ohne Angabe `SPRACHE_VORGABE` |
| `response_format` | `json` (Vorgabe, `{"text": …}`), `text`, `verbose_json` (Beiträge mit `start`, `end`, `speaker`, `text`), `srt`, `vtt` |
| `model` | wird angenommen und nicht gebraucht |

Der Text hat eine Zeile je Beitrag, `[mm:ss] speaker_0: …`, ab einer Stunde
mit Stunden; dieselben Sprecher und dasselbe Zusammenfassen wie in der
Oberfläche, nur am Stück auf dem Server. Auf den Testaufnahmen liefert sie
Beitrag für Beitrag dasselbe wie die Oberfläche. Fehler kommen als
`{"error": {"message": …}}`: 401 ohne oder mit falschem Schlüssel, geprüft vor
dem Upload; 413 zu groß oder zu lang; 415 kein Audio; 503 ausgelastet
(`GLEICHZEITIG_API` Anfragen zugleich, Vorgabe 2). Die Datei darf ohne
Content-Length kommen (so schickt Open WebUI), die Grenze gilt beim Lesen.
Die Aufnahme ist gleich nach der Antwort gelöscht, auch bei Abbruch.

## Datenschutz

- **Das Transkript landet im Kontext des Sprachmodells.** Bei einem
  Cloud-Modell, auch bei Claude, verlässt es damit den Rechner.
- **Open WebUI behält, was man anhängt:** die Aufnahme und ihr Transkript als
  Datei, bis jemand sie dort löscht. southbyte-transkript selbst behält nichts.
