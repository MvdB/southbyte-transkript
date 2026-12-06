# Kubernetes-Betrieb

Ein Pod mit zwei Containern auf **einem GPU-Häppchen** (MIG-Instanz) oder
einer ganzen GPU:

| Container | Image | GPU | Aufgabe |
|---|---|---|---|
| `modelle` | `southbyte-transkript-kombi` | ein MIG-Häppchen oder eine GPU | Nemotron-3-Diarization (Port 8020) und Rumble-2-Flash (Port 8021) |
| `web` | `southbyte-transkript-web` | keine | Oberfläche (Port 8030), spricht die Modelle über `localhost` an |

Schlichte YAML-Dateien mit Kustomize, kein Helm: `kubectl apply -k k8s/`.
Weg B (Nemotron-3.5-Transcribe allein) gibt es nur für compose: Er braucht
eine ganze Blackwell-GPU und ein lokal gebautes Image.

| Datei | Inhalt |
|---|---|
| `kustomization.yaml` | Namespace, Image-Quellen, optional anderes MIG-Profil |
| `namespace.yaml` | Namespace mit Pod-Security-Profil `restricted` |
| `deployment.yaml` | der Pod: zwei Container, ohne root, nur lesbares Dateisystem |
| `service.yaml` | nur Port 8030 der Oberfläche |
| `ingress.yaml` | Zugang aus dem Netz — **Hostname und TLS-Secret eintragen** |
| `networkpolicy.yaml` | rein nur auf 8030, raus gar nichts |
| `modelle-pvc.yaml` | Modellspeicher |
| `signaturpruefung.yaml` | optional, nicht in Kustomize: Kyverno-Regel, die nur signierte Images zulässt |

## Wie viel GPU

Gemessen am 06.12.2026 im Kombi-Image (Spitzenwerte, `torch.cuda.max_memory_reserved`):

| Teil | Geladen | Spitze |
|---|---|---|
| Rumble-2-Flash (transformers) | 1,0 GB | 3,2 GB bei einem 2-min-Stück (längere Beiträge werden geteilt) |
| Nemotron-3-Diarization | 0,6 GB | 2,4 GB bei 44 min, 5,1 GB bei 2 h Audio |
| CUDA-Grundlast, zwei Prozesse | ~1 GB | |

Eine Zwei-Stunden-Aufnahme braucht damit rund 9 GB. Die Diarisierung wächst
mit der Aufnahmelänge (~2,3 GB je Stunde); für vier Stunden am Stück sollte
das Häppchen rund 14 GB GPU-Speicher haben. Rechenleistung ist kein Engpass:
zwei Modelle unter 1B Parametern.

Das Deployment verlangt `nvidia.com/gpu: 1`. Das passt für eine ganze GPU und
für MIG-Strategie `single`. Bei `mixed` (verschiedene Häppchengrößen auf
einem Knoten) heißt die Ressource nach dem Profil, `nvidia.com/mig-<profil>`;
umstellen über den Patch in `kustomization.yaml`. Ohne MIG teilt sich der
Container die GPU mit allem anderen darauf, ohne Speichertrennung.

## Images

Der Workflow [`.github/workflows/images.yml`](../.github/workflows/images.yml)
baut bei jedem Versions-Tag `v*` beide Images für **`linux/amd64` und
`linux/arm64`** und legt sie als Manifest-Liste nach
`ghcr.io/mvdb/southbyte-transkript-{kombi,web}:<version>`. Vor Tag und
Signatur scannt Trivy jedes Architektur-Image über seinen Digest (HIGH und
CRITICAL mit verfügbarem Fix); eine CRITICAL-Lücke im Web-Image hält den Lauf
an. Vorabversionen (`v0.1.0-rc1`) bekommen kein `latest`. Das Kombi-Image ist
rund 7,5 GB groß.

### Signatur prüfen

Schlüssellos: geprüft wird, dass genau dieser Workflow in genau diesem
Repository das Image gebaut hat.

```bash
cosign verify ghcr.io/mvdb/southbyte-transkript-kombi:0.1.0 \
  --certificate-identity-regexp '^https://github\.com/MvdB/southbyte-transkript/\.github/workflows/images\.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Im Cluster übernimmt das eine Zulassungsprüfung mit denselben beiden Angaben.
Für Kyverno ab v1.20 liegt sie bereit:
[`signaturpruefung.yaml`](signaturpruefung.yaml) lässt im Namespace nur Images
zu, die dieser Workflow signiert hat, und schreibt den Tag auf den Digest fest
(`kubectl apply -f k8s/signaturpruefung.yaml`). Auch die beiden
Architektur-Images sind einzeln signiert, die Prüfung greift also auch, wenn
der Knoten nur den Digest seiner Architektur auflöst. Mit der Kyverno-CLI
geprüft ist, dass die Regel lädt, fremde Images durchlässt und
Transkript-Images ohne geprüften Digest abweist; gegen einen Cluster noch
nicht.

### In eine eigene Registry spiegeln

Ohne Neubau, der Digest bleibt gleich. `cosign copy` nimmt die Signaturen mit,
`skopeo copy --all` nicht:

```bash
cosign copy ghcr.io/mvdb/southbyte-transkript-kombi:0.1.0 \
  <registry>/southbyte/southbyte-transkript-kombi:0.1.0
cosign copy ghcr.io/mvdb/southbyte-transkript-web:0.1.0 \
  <registry>/southbyte/southbyte-transkript-web:0.1.0
```

Danach in `kustomization.yaml` unter `images:` den `newName` auf die eigene
Registry setzen. Braucht sie Zugangsdaten, kommen sie als Pull-Secret
`transkript-registry` in den Namespace:

```bash
kubectl -n transkript create secret docker-registry transkript-registry \
  --docker-server=<registry> --docker-username=<name> --docker-password=<token>
```

## Modelle in den Speicher

Die Modelle stecken nicht im Image. Der PVC `transkript-modelle` muss diese
Ordner enthalten:

```
nvidia--Nemotron-3-Diarization/Nemotron-3-Diarization.nemo
Reson8--Rumble-2-Flash/
```

Einmalig befüllen über einen Hilfs-Pod, der den PVC beschreibbar einhängt
(die NetworkPolicy betrifft nur den Transkript-Pod, nicht diesen):

```bash
kubectl apply -k k8s/
kubectl -n transkript run befuellen --image=busybox --restart=Never \
  --overrides='{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":10001,"seccompProfile":{"type":"RuntimeDefault"}},
  "volumes":[{"name":"m","persistentVolumeClaim":{"claimName":"transkript-modelle"}}],
  "containers":[{"name":"befuellen","image":"busybox","command":["sleep","3600"],
  "securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}},
  "volumeMounts":[{"name":"m","mountPath":"/modelle"}]}]}}'
kubectl -n transkript cp ~/hf_models/nvidia--Nemotron-3-Diarization befuellen:/modelle/
kubectl -n transkript cp ~/hf_models/Reson8--Rumble-2-Flash befuellen:/modelle/
kubectl -n transkript delete pod befuellen
kubectl -n transkript rollout restart deployment/transkript
```

Der Hilfs-Pod erfüllt das Profil `restricted` des Namespace. Liegt der
Modellspeicher im Cluster schon auf einem Volume (NFS o. ä.), das statt des
PVC im Deployment eintragen. Die Modelle in den Revisionen aus dem README
herunterladen: Die Diarisierung prüft die Prüfsumme ihrer `.nemo`-Datei, und
bei einer anderen Datei wird der Pod nicht bereit (`MODELL_SHA256`).

## Eigenes Erscheinungsbild

Eingebaut ist nur das Thema `southbyte`. Ein eigenes (Name, Farben, Logo)
kommt als ConfigMap `transkript-themen` und wird nach `/themen` gemountet;
fehlt sie, startet der Pod mit dem eingebauten. Eine ConfigMap kennt keine
Unterordner, das Logo liegt deshalb flach neben der JSON-Datei und heißt dort
auch so (`"datei": "hauslogo.png"`). Aufbau der Datei wie
[`web/themes/southbyte.json`](../web/themes/southbyte.json).

```bash
kubectl -n transkript create configmap transkript-themen \
  --from-file=hausthema.json --from-file=hauslogo.png
kubectl -n transkript set env deployment/transkript -c web THEME=hausthema
```

## Sicherheit ohne Anmeldung

Wer im Netz ist, darf die Oberfläche nutzen — gewollt, aber nur in einem
vertrauenswürdigen internen Netz. **Nicht direkt ins Internet:** Ist der Host
von weiter her erreichbar, gehören eine Anmeldung und eine Grenze je Client
davor (Beispiel auskommentiert in [`ingress.yaml`](ingress.yaml)). Innerhalb
des Netzes zählt, dass niemand an die Aufnahme eines anderen kommt,
präparierte Dateien nichts ausrichten und niemand den Dienst für alle
lahmlegt:

- **Keine Sitzungen, keine Cookies** — nichts, was man übernehmen könnte.
- **Kennung als Schlüssel:** Jede Aufnahme bekommt 256 Bit Zufall. Nur der
  hochladende Browser kennt sie, sie steht nur im Körper von POST-Anfragen
  (nie in einer URL, also nie in einem Ingress-Protokoll) und verschwindet
  mit der Aufnahme, sobald das Protokoll steht.
- **Nichts Dauerhaftes:** Aufnahmen liegen nur im Pod (`emptyDir`), als
  WAV-Fassung, werden nach dem Protokoll gelöscht, spätestens nach
  `AUFBEWAHRUNG_H` Stunden; ein Neustart nimmt alles mit. Die Texte der
  Beiträge gibt der Server an den Browser weiter, ohne sie zu speichern.
  Namen und das fertige Protokoll entstehen im Browser.
- **Präparierte Dateien:** Nur Audio- und Videocontainer mit einem Audio-Codec
  von einer festen Liste kommen bis ffmpeg, und ffmpeg darf nur deren Decoder
  öffnen; Playlists und Listenformate, die weitere Dateien oder Adressen
  nachladen, werden vorher abgewiesen. ffmpeg darf nur lokale Dateien lesen, jeder Aufruf
  hat eine Zeitgrenze. Die Dauer ist begrenzt (`MAX_DAUER_S`, 4 h), vorab
  und hart beim Umwandeln: Stille packt sich auf fast nichts zusammen, 10 h
  passen in 6,8 MB. Der Dateiname aus dem Browser wird nie als Pfad benutzt.
- **Browser:** strenge Content-Security-Policy (nur eigene Skripte, kein
  Inline-Code, kein Einbetten in fremde Seiten), Texte aus dem Modell werden
  nie als HTML gelesen.
- **Grenzen:** 200 MB je Upload, 64 KB für jeden anderen POST, beides
  geprüft, bevor gelesen wird; ein Upload, der 60 s stockt, wird beendet.
  2 GB für alle gleichzeitig liegenden Aufnahmen, vorgemerkt vor dem Lesen,
  drei Diarisierungen und vier Transkript-Anfragen zugleich (`GLEICHZEITIG`,
  `GLEICHZEITIG_TEXT`); darüber freundlich 503 statt eines geräumten Pods.
  Zeitfenster müssen in der Aufnahme liegen, die ASR bekommt nur das Fenster
  eines Beitrags, und wer auflegt, gibt seinen Platz frei.
- **Auskunft:** Fehlermeldungen nennen weder Pfade noch interne Adressen,
  `/health` nur den Zustand.
- **Pod:** beide Container ohne root, ohne Capabilities, mit seccomp und nur
  lesbarem Dateisystem; beschreibbar sind nur begrenzte `emptyDir`-Volumes,
  nicht die Platte des Knotens. Der Namespace erzwingt das Profil
  `restricted`, die NetworkPolicy lässt nichts hinaus.

Prüfen lässt sich das gegen die laufende Installation:

```bash
python3 pruefung/sicherheit.py --url https://transkript.example.invalid
```

Exitcode = Zahl der Fehler. Lokal zusätzlich mit
`--container transkript-kombi --container transkript-web` (prüft im Container,
dass nichts als root läuft und kein Dateiname als Pfad durchschlug).

## Worauf man achten muss

- **Last ohne Anmeldung:** Jeder im Netz kann Aufnahmen schicken. Die
  Modelle rechnen eine nach der anderen, die Plätze oben sind schnell belegt,
  dann bekommen andere 503. Gegen absichtliche Last hilft nur, was vor dem
  Ingress steht: Anmeldung und eine Grenze je Client.
- **Erster Aufruf lädt die Modelle** (rund 9 s), danach rund 0,3 s je Beitrag
  (gemessen an einer echten 30-min-Aufnahme, siehe `eval/`).
- **Sprache:** `SPRACHEN_ERLAUBT=de,en` ist gesetzt; erkennt Rumble etwas
  anderes, läuft der Beitrag mit der Sprache des Sprechers noch einmal.
- **Ingress:** Die Annotationen in `ingress.yaml` gelten für ingress-nginx.
  Ein anderer Controller braucht eigene für dieselben drei Werte: Uploads bis
  200 MB, 900 s Antwortzeit, keine Pufferung des Uploads.
- **Ungeprüft:** Gebaut und gemessen ist alles auf arm64 (DGX Spark, ohne
  MIG) mit compose. Ein Lauf auf amd64 und unter Kubernetes steht noch aus;
  die Manifeste sind nur mit `kubectl kustomize` geprüft, nicht gegen einen
  Cluster.
