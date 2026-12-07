/* Anbindung an den Server: die vier Aufrufe, die die Oberflaeche kennt.
 * Theming, Zeitachse, Protokoll und Export in app.js wissen nichts davon,
 * wohin gefragt wird.
 */
"use strict";

const ANBINDUNG = {
  name: "server",

  async thema() {
    return (await fetch("/api/thema")).json();
  },

  /* Gibt die Zeitachse zurueck, falls der Modelldienst ihn mitliefert samt Text. */
  async diarisieren(datei) {
    const koerper = new FormData();
    koerper.append("datei", datei);
    const r = await fetch("/api/diarisieren", { method: "POST", body: koerper });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || r.statusText);
    return d;
  },

  /* Text fuer ein Segment. null heisst: es gab schon welchen.
     503 heisst: alle Plaetze belegt (andere Nutzer). Dann kurz warten und noch
     einmal, statt das Segment leer zu lassen. */
  async transkript(lauf, s) {
    for (let versuch = 1; ; versuch++) {
      const koerper = new FormData();
      koerper.append("kennung", lauf.kennung);
      koerper.append("start", s.start);
      koerper.append("ende", s.ende);
      koerper.append("sprache", lauf.sprache);
      const r = await fetch("/api/transkript", { method: "POST", body: koerper });
      const d = await r.json();
      if (r.status === 503 && versuch < 8) {
        await new Promise((weiter) => setTimeout(weiter, 1000 * versuch));
        continue;
      }
      if (!r.ok) throw new Error(d.detail || r.statusText);
      return d.text;
    }
  },

  /* Aufraeumen, sobald das Protokoll steht. */
  async fertig(lauf) {
    if (lauf.kennung) {
      // Kennung im Koerper, nicht in der URL: URLs stehen in Zugriffsprotokollen.
      const koerper = new FormData();
      koerper.append("kennung", lauf.kennung);
      fetch("/api/aufnahme/loeschen", { method: "POST", body: koerper }).catch(() => {});
    }
  },
};
