# Sicherheit

## Unterstützte Stände

Gepflegt wird nur der jeweils neueste Versions-Tag und `main`.

## Schwachstelle melden

Bitte **kein** öffentliches Issue. Gemeldet wird vertraulich über
[Security Advisories](../../security/advisories/new) dieses Repositorys,
mit Beschreibung und, wo möglich, Schritten zum Nachstellen.

## Sicherheitsmodell in Kürze

Die Anwendung hat bewusst **keine Anmeldung**: Wer sie im Netz erreicht, darf
sie nutzen. Sie gehört deshalb in ein vertrauenswürdiges internes Netz und
**nicht direkt ins Internet**. Wer sie weiter öffnet, setzt eine Anmeldung
(etwa oauth2-proxy oder die des Ingress) und eine Grenze je Client davor;
ein Beispiel steht auskommentiert in [`k8s/ingress.yaml`](k8s/ingress.yaml).
compose veröffentlicht die Oberfläche deshalb nur auf `127.0.0.1`.

Geschützt werden die einzelne Aufnahme und die Verfügbarkeit:

- **Kennung:** Eine Aufnahme ist nur über ihre Kennung erreichbar (256 Bit
  Zufall), die nur der hochladende Browser kennt. Keine Sitzungen, keine
  Cookies.
- **Was der Server behält:** die Aufnahme als WAV-Fassung, bis das Protokoll
  steht, spätestens bis `AUFBEWAHRUNG_H`. Unter Kubernetes liegt sie nur im Pod
  (`emptyDir`), unter compose im Volume `aufnahmen`, das einen Neustart
  übersteht; Abgelaufenes räumt der Dienst beim Start und alle 15 min weg,
  `docker compose down -v` sofort. Die Texte der Beiträge erzeugt der Server
  bei Weg A und gibt sie an den Browser weiter, ohne sie zu speichern; bei
  Weg B kommen sie mit der Zeitachse und liegen bis zum Löschen neben der
  Aufnahme. Sprechernamen und das fertige Protokoll entstehen im Browser und
  erreichen den Server nie.
- **Präparierte Dateien:** ffprobe liest die Datei zuerst, nur als lokale
  Datei, nur mit den Demuxern einer festen Formatliste und mit Zeitgrenze.
  An ffmpeg geht sie nur, wenn ihre erste Tonspur einen Codec von einer festen
  Liste hat; ffmpeg darf nur deren Decoder öffnen und dekodiert keine
  Videospur. Die Dauer ist begrenzt
  (`MAX_DAUER_S`, Vorgabe 4 h), vorab und noch einmal hart beim Umwandeln,
  denn Stille packt sich auf fast nichts zusammen (10 h in 6,8 MB).
  Dateinamen vom Client werden nie verwendet.
- **Überlast:** Jeder POST hat eine Größengrenze, die greift, bevor er gelesen
  wird. Diarisierung und Transkript haben eine feste Zahl Plätze
  (`GLEICHZEITIG`, `GLEICHZEITIG_TEXT`), darüber gibt es sofort 503; der
  Platz für liegende Aufnahmen (`ABLAGE_MAX_MB`) wird vorgemerkt, bevor ein
  Upload gelesen ist. Zeitfenster werden auf die Aufnahme beschränkt, und wer
  auflegt, gibt seinen Platz frei. Ohne Anmeldung kann trotzdem jeder, der
  die Oberfläche erreicht, diese Plätze belegen — gegen böswillige Last hilft
  nur, was davor steht.
- **Auskunft nach außen:** Fehlermeldungen bleiben allgemein, ffmpeg-Ausgaben
  und interne Adressen stehen nur im Containerprotokoll. `/health` nennt nur
  den Zustand.
- **Modelldateien:** Die Diarisierung lädt ihre `.nemo`-Datei, die mit
  pickle gespeicherte Gewichte enthält, nur mit passender Prüfsumme
  (`MODELL_SHA256`); Rumble lädt nur safetensors. Die getesteten Revisionen
  stehen im README.
- **Browser und Betrieb:** Content-Security-Policy und Sicherheitsheader,
  Container ohne root, ohne Capabilities und mit nur lesbarem Dateisystem,
  unter Kubernetes zusätzlich Pod-Security-Profil `restricted` und eine
  NetworkPolicy ohne ausgehenden Verkehr. Eine optionale Kyverno-Regel lässt
  im Cluster nur signierte Images zu ([`k8s/signaturpruefung.yaml`](k8s/signaturpruefung.yaml)).

Ausführlich in [`k8s/README.md`](k8s/README.md#sicherheit-ohne-anmeldung),
geprüft von [`pruefung/sicherheit.py`](pruefung/sicherheit.py).

## Lieferkette

Images werden nur von [`images.yml`](.github/workflows/images.yml) gebaut,
tragen SBOM und Herkunftsbescheinigung und sind schlüssellos mit Cosign
signiert. Prüfen: [`k8s/README.md`](k8s/README.md#signatur-prüfen).

- **Festgenagelt:** Actions auf Commits (das Repository lässt nichts anderes
  zu), Basis-Images auf Digests, jedes Python-Paket beider Images samt
  Prüfsumme ([`web/requirements.txt`](web/requirements.txt),
  [`kombi/requirements.txt`](kombi/requirements.txt)). NeMo kommt als Archiv
  eines festen Commits, ebenfalls mit Prüfsumme. Gebaut wird ohne Pakete, die
  nicht in der Liste stehen, auch nicht als Bauwerkzeug.
- **Erst prüfen, dann veröffentlichen:** Trivy scannt jedes Image über seinen
  Digest, bevor es einen Tag oder eine Signatur bekommt. Eine Lücke der Stufe
  HIGH oder CRITICAL, für die es einen Fix gibt, hält den Lauf an, in beiden
  Images. Die Lockdateien prüft Trivy zusätzlich bei jedem PR und einmal die
  Woche, damit neue Lücken auch zwischen zwei Releases auffallen.
- **Weg B** wird nicht veröffentlicht, sondern lokal gebaut: das vLLM-Image per
  Digest, dazu 67 Pakete mit Prüfsumme ([`transcribe/requirements.txt`](transcribe/requirements.txt)),
  NeMo als Archiv eines festen Commits. vLLM hört nur im Container
  (`127.0.0.1`); von außen kommt man nur über den Adapter, der dieselbe
  Audioprüfung nutzt wie Weg A.
- **Abwarten:** Dependabot schlägt neue Versionen erst nach sieben Tagen vor;
  kaputte oder kompromittierte Releases fallen meist vorher auf.
  Sicherheitsupdates warten nicht.
