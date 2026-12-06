# Eigene Themen

Dieser Ordner wird nur lesend nach `/themen` in die Oberfläche gemountet
(`THEMEN_PFAD`, Vorgabe dieser Ordner). Sein Inhalt bleibt außerhalb des
Repositorys, nur diese Datei ist eingecheckt.

Ein Thema besteht aus zwei Teilen:

```
themen/
  hausthema.json        dieselben Schlüssel wie web/themes/southbyte.json
  assets/hauslogo.png   nur bei "logo": {"art": "bild", "datei": "assets/hauslogo.png"}
```

Gestartet wird mit `THEME=hausthema docker compose up -d`.
Ein Thema hier gewinnt gegen ein gleichnamiges eingebautes. Ein unbekanntes
Thema lässt den Container beim Start scheitern, statt still auf die Vorgabe
zu fallen.

Unter Kubernetes kommt derselbe Ordner aus einer ConfigMap, siehe
[`k8s/README.md`](../k8s/README.md).
