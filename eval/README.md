# Messungen

Hier liegt, womit die Zahlen im README belegt sind. Beide Skripte fragen die
**laufenden Dienste** über HTTP, bewerten also genau das, was das Produkt
ausliefert, nicht einen Modellaufruf daneben.

Alle Ergebnisse vom 06.12.2026, gemessen mit dem Kombi-Image auf arm64
(DGX Spark) über compose.

## Diarisierung: `vergleich_der.py`

Misst die Diarisierungsgüte (DER) gegen ein Testset mit RTTM-Wahrheit. Die
DER-Rechnung kommt aus NeMo (`score_labels_from_rttm_labels`, intern md-eval,
der NIST-Standard); eine eigene Implementierung würde am Ende sich selbst
messen. Deshalb läuft das Skript in einem Container aus dem Kombi-Image, das
NeMo mitbringt, und fragt den laufenden Dienst über das compose-Netz:

```bash
docker run --rm --network southbyte-transkript_default --user "$(id -u)" -e HOME=/tmp \
  -v "$PWD/eval:/eval:ro" -v <testset-verzeichnis>:/daten:ro -v "$PWD/eval/ergebnisse:/raus" \
  --entrypoint python3 ghcr.io/mvdb/southbyte-transkript-kombi:0.1.0 \
  /eval/vergleich_der.py --manifest /daten/manifest.jsonl \
  --dienst kombi=http://kombi:8020 --ziel /raus/<datum>_der_kombi.json
```

Die Pfade im Manifest müssen auf `/daten` zeigen. Zwei Strengegrade,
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
allein, NVFP4 über Marlin auf dem DGX Spark). Belege:
[`…der_transcribe.json`](ergebnisse/2026-12-06_der_transcribe.json),
[`…asr_e2e_transcribe.json`](ergebnisse/2026-12-06_asr_e2e_transcribe.json),
[`…gemischt_transcribe-gemischt.json`](ergebnisse/2026-12-06_asr_e2e_gemischt_transcribe-gemischt.json).

| | Weg A: Diarisierung + Rumble | Weg B: Transcribe |
|---|---|---|
| DER streng, 2sprecher_klar / _kurz / _ueberlappung | 4,5 / 15,0 / 4,8 % | 2,1 / 27,3 / 5,3 % |
| DER streng, 4sprecher_besprechung | **31,4 %**, 3 von 4 Sprechern | 72,3 %, 2 von 4 Sprechern |
| **DER streng, Mittel** | **13,9 %** | 26,8 % |
| WER 2sprecher_klar / _kurz | 0,000 / 0,333 | **0,000 / 0,000** |
| WER 4sprecher_besprechung | **0,036** | 0,364 |
| WER, Mittel ohne Überlappung | 0,123 | 0,121 |
| WER, Überlappung | 0,054 | **0,000** |
| WER, gemischte Szenen | **0,015** | 0,023 |
| Sprache je Beitrag | erkannt (16 von 16 mit `de,en`) | keine Angabe |
| 30-min-Hörspiel | Zeitachse nach 5 s, Text nach 92 s | alles zusammen nach 132 s |

Weg B schreibt Zweiergespräche fehlerfrei, auch die kurzen Einwortbeiträge,
an denen Rumble ohne Umgebung scheitert. In der Vierer-Besprechung findet er
aber nur zwei Stimmen, und seine Wortzeiten verrutschen: die Wörter von B
(laut Wahrheit 4,9 bis 7,6 s) setzt er in den Beitrag von C (ab 8,2 s). Ein
zweiter Lauf mit gröberer Segmentbildung kam auf 23,2 % DER; die Werte
streuen also. Weg A bleibt die Vorgabe: bessere Sprechertrennung ab drei
Stimmen, Zeitachse nach Sekunden statt Minuten, Sprache je Beitrag, Aufnahmen
bis 4 h statt 1 h, und er passt auf ein kleines GPU-Häppchen.

## Was die Zahlen nicht sagen

Alle Szenen mit Referenz sind **synthetisch** und kurz: vier deutsche, zwei
gemischte.
Das reicht, um Änderungen am Code gegeneinander zu messen (dieselben Werte
vor und nach einem Umbau heißen: nichts kaputt gemacht), aber nicht für eine
Aussage über echte Besprechungsaufnahmen.
