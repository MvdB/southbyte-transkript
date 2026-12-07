# Messungen

Hier liegt, womit die Zahlen im README belegt sind. Beide Skripte fragen die
**laufenden Dienste** über HTTP, bewerten also genau das, was das Produkt
ausliefert, nicht einen Modellaufruf daneben.

Alle Ergebnisse vom 06.12.2026, gemessen auf arm64 (DGX Spark) über compose,
Weg A mit dem Kombi-Image, Weg B mit dem lokal gebauten Transcribe-Image.

## Diarisierung: `vergleich_der.py`

Misst die Diarisierungsgüte (DER) gegen ein Testset mit RTTM-Wahrheit. Die
DER-Rechnung kommt aus NeMo (`score_labels_from_rttm_labels`, intern md-eval,
der NIST-Standard); eine eigene Implementierung würde am Ende sich selbst
messen. Deshalb läuft das Skript in einem Container aus dem Kombi-Image, das
NeMo mitbringt, und fragt den laufenden Dienst über das compose-Netz:

```bash
T=$(realpath ../southbyte-tts/testset/diarisierung)
sed 's#"[^"]*/testset/diarisierung/#"/daten/#g' "$T/manifest.jsonl" > /tmp/manifest.jsonl
docker run --rm --network southbyte-transkript_default --user "$(id -u)" -e HOME=/tmp \
  -v "$PWD/eval:/eval:ro" -v "$T:/daten:ro" -v /tmp/manifest.jsonl:/manifest.jsonl:ro \
  -v "$PWD/eval/ergebnisse:/raus" \
  --entrypoint python3 ghcr.io/mvdb/southbyte-transkript-kombi:0.1.0 \
  /eval/vergleich_der.py --manifest /manifest.jsonl \
  --dienst kombi=http://kombi:8020 --ziel /raus/<datum>_der_kombi.json
```

`sed` biegt die Pfade im Manifest auf `/daten` um. Zwei Strengegrade,
weil die Zahl ohne diese Angabe nicht lesbar ist:

- **streng:** collar 0,00, Überlappung zählt mit. So bewertet NVIDIA selbst.
- **üblich:** collar 0,25, Überlappung ignoriert. Die in der Literatur
  verbreitete Nachsicht; dieselbe Vorhersage sieht damit besser aus.

[`ergebnisse/2026-12-06_der_kombi.json`](ergebnisse/2026-12-06_der_kombi.json),
vier synthetische deutsche Szenen aus `southbyte-tts/testset/diarisierung`:

| Szene | Sprecher gefunden | streng | üblich |
|---|---|---|---|
| 2sprecher_klar | 2 von 2 | 4,5 % | 3,4 % |
| 2sprecher_kurz | 2 von 2 | 15,0 % | 0,0 % |
| 2sprecher_ueberlappung | 2 von 2 | 4,8 % | 3,5 % |
| 4sprecher_besprechung | 3 von 4 | 31,4 % | 28,8 % |
| **Mittel** | | **13,9 %** | 8,9 % |

Rechenzeit 0,04 s für die 20,5 s von `2sprecher_klar`.

## Text: `vergleich_asr.py`

Geht den Weg des Produkts: Aufnahme an `/api/diarisieren`, dann jeder
Beitrag einzeln an `/api/transkript`, die Texte hintereinander gegen die
Referenz (WER). Kurze Einwortbeiträge („Ja.", „Gut.") haben dabei keinen
Kontext und sind die schwerste Stelle. Szenen, Referenztexte und WER-Rechnung
kommen aus dem Geschwister-Repository
[southbyte-tts](https://github.com/MvdB/southbyte-tts), damit die Zahlen mit
den dortigen ASR-Messungen vergleichbar bleiben; es muss neben diesem
Repository liegen.

```bash
docker compose up -d
python3 eval/vergleich_asr.py kombi
python3 eval/vergleich_asr.py kombi-auto --gemischt --sprache auto
```

[`ergebnisse/2026-12-06_asr_e2e_kombi.json`](ergebnisse/2026-12-06_asr_e2e_kombi.json),
Sprache Deutsch fest:

| Szene | WER |
|---|---|
| 2sprecher_klar | 0,000 |
| 2sprecher_kurz | 0,333 |
| 4sprecher_besprechung | 0,036 |
| **Mittel ohne Überlappung** | **0,123** |
| 2sprecher_ueberlappung | 0,054 |

## Gemischte Sprachen: `gemischt/`

Zwei synthetische deutsch-englische Szenen: eine, in der jeder seine Sprache
spricht, eine, in der dieselbe Person mitten drin ins Englische wechselt,
beide mit kurzen Beiträgen wie „Okay.", „Yes.", „Sure.". Mit `--gemischt`
zählt `vergleich_asr.py` zusätzlich, wie viele Beiträge die richtige Sprache
bekamen (Wahrheit aus der RTTM, je Beitrag nach größter Überschneidung).

| Einstellung | WER | richtige Sprache | Beleg |
|---|---|---|---|
| automatisch | 0,015 | 15 von 16 | [`…gemischt_kombi-auto.json`](ergebnisse/2026-12-06_asr_e2e_gemischt_kombi-auto.json) |
| automatisch, `SPRACHEN_ERLAUBT=de,en` | 0,015 | **16 von 16** | [`…gemischt_kombi-auto-deen.json`](ergebnisse/2026-12-06_asr_e2e_gemischt_kombi-auto-deen.json) |

Die Audiodateien sind nicht eingecheckt, nur Text und RTTM-Wahrheit.
[`gemischt/baue_gemischt.py`](gemischt/baue_gemischt.py) erzeugt sie mit dem
Qwen3-TTS-Adapter aus `southbyte-tts` neu. Auch
`pruefung/sicherheit.py` braucht `sprecher_wechselt.wav` als Testaufnahme mit
Sprache.

## Echte Aufnahme: Laufzeit

Eine 30-minütige Hörspielfolge, 48 kHz Stereo als MP3, über die Oberfläche
mit Sprache „automatisch". Die Aufnahme liegt nicht im Repository, die Rechte
liegen beim Sender; deshalb hier nur Kennzahlen, kein Text. Ohne Referenz
misst das nur Laufzeit und Robustheit, keine Genauigkeit.

| | |
|---|---|
| Zeitachse | 4,7 s Wanduhr, davon 2,5 s Modell; 8 erkannte Stimmen (die wahre Zahl ist nicht nachgezählt), 294 Beiträge (523 vor dem Zusammenfassen) |
| Text | 92 s für alle Beiträge, 0,31 s je Beitrag; 0 Fehler, 13 Beiträge leer |
| Sprache | 288 Deutsch, 6 Fehlgriffe (Niederländisch, Dänisch, Ungarisch); mit `SPRACHEN_ERLAUBT=de,en` würden sie verworfen und mit der Sprache des Sprechers neu geschrieben |

## Weg A gegen Weg B

Dieselben Skripte gegen Weg B (`compose.transcribe.yaml`, Nemotron-3.5-Transcribe
allein, vLLM 0.33.0 mit den Startwerten der Modellkarte: FP4 über
FlashInfer-CUTLASS, MTP mit 8 Token). Die Zeitachse kommt aus den
Sprechersegmenten des Modells. Den Text gibt es auf zwei Arten: aus dem einen
Durchgang, über die Wortzeiten verteilt (Vorgabe), oder je Segment aus seinem
Zeitfenster (`WORTZEITEN=0`). Belege:
[`…der_transcribe.json`](ergebnisse/2026-12-06_der_transcribe.json),
[`…asr_e2e_transcribe.json`](ergebnisse/2026-12-06_asr_e2e_transcribe.json),
[`…asr_e2e_transcribe-fenster.json`](ergebnisse/2026-12-06_asr_e2e_transcribe-fenster.json)
und die beiden `gemischt`-Dateien.

| | Weg A | Weg B, Wortzeiten | Weg B, Fenster |
|---|---|---|---|
| DER streng, Mittel | 13,9 % | **13,5 %** | **13,5 %** |
| DER, Vierer-Besprechung | 31,4 %, 3 von 4 | 30,9 %, 3 von 4 | 30,9 %, 3 von 4 |
| WER 2sprecher_klar / _kurz | 0,000 / 0,333 | 0,000 / **0,067** | 0,000 / 0,467 |
| WER 4sprecher_besprechung | 0,036 | 0,109 | **0,018** |
| WER, Mittel ohne Überlappung | 0,123 | **0,059** | 0,162 |
| WER, Überlappung | 0,054 | **0,000** | **0,000** |
| WER, gemischte Szenen | **0,015** | 0,142 | **0,015** |
| Sprache je Beitrag | erkannt (16 von 16 mit `de,en`) | keine Angabe | keine Angabe |
| 30-min-Hörspiel | Zeitachse nach 5 s, Text nach 92 s | alles nach 142 s, dazu 25 s für 46 leere Segmente | |

Die Sprechertrennung ist gleichauf; das Modell nutzt dafür Nemotron-3-Diarization
als eigenen Encoder. Beim Text gewinnt der eine Durchgang, solange die
Wortzeiten stimmen: auch Einwortbeiträge stehen richtig. Bei schnellen
Wechseln verrutschen sie aber. In der Vierer-Besprechung setzt die Ausrichtung
die Wörter von B in den Beitrag von C, in einer gemischten Szene landen Sätze
beim falschen Sprecher oder doppelt; ein früherer Lauf derselben Szene war
fehlerfrei, die Werte streuen. Der Fenster-Weg hat dieses Problem nicht, verliert
aber wie Weg A den Zusammenhang bei sehr kurzen Beiträgen.

Weg A bleibt die Vorgabe: Zeitachse nach Sekunden statt Minuten, Sprache je
Beitrag, keine Sätze, die eine Wortausrichtung zum falschen Sprecher oder
doppelt setzt, Aufnahmen bis 4 h statt 1 h, und er
passt auf ein kleines GPU-Häppchen.

Auf vLLM 0.34.0 läuft das Modell ebenfalls, dort aber ohne Zeitstempel: das
Plugin aus NeMo Speech unterstützt bisher bis 0.33.0, und vLLMs eigene
Implementierung lädt den Zeitstempelkopf nicht.

## Was die Zahlen nicht sagen

Alle Szenen mit Referenz sind **synthetisch** und kurz: vier deutsche, zwei
gemischte.
Das reicht, um Änderungen am Code gegeneinander zu messen (dieselben Werte
vor und nach einem Umbau heißen: nichts kaputt gemacht), aber nicht für eine
Aussage über echte Besprechungsaufnahmen.
