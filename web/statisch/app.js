/* Oberflaeche in drei Schritten: Thema anwenden, diarisieren, Segmente fuellen.
   Bewusst ohne Framework — eine Seite, ein Zweck, keine Build-Kette. */
"use strict";

let THEMA = null;
let SEGMENTE = [];
// Namen, die der Nutzer den Sprechern gibt. Liegen nur in dieser Seite: nichts
// davon geht an den Server, ein neuer Lauf oder ein Neuladen beginnt leer.
let NAMEN = {};
const NAME_MAX = 60;
// Eine Zeile, auch wenn Modell oder Eingabe Umbrueche liefern: sonst koennte ein
// Text in Markdown eine Ueberschrift oder Liste beginnen und SRT-Bloecke
// zerreissen.
const einzeilig = (t) => String(t ?? "").replace(/\s+/g, " ").trim();
const anzeige = (sp) => einzeilig(NAMEN[sp]) || sp;
const alleSprecher = () => [...new Set(SEGMENTE.map((s) => s.sprecher))].sort();
// Alles, was die Anbindung ueber den laufenden Auftrag wissen muss.
let LAUF = { kennung: null, sprache: "de", datei: null };

const $ = (id) => document.getElementById(id);
const zeit = (s) => {
  const m = Math.floor(s / 60), r = Math.floor(s % 60);
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
};

/* --- Thema --- */

function themaAnwenden(t) {
  const w = document.documentElement.style;
  for (const [k, v] of Object.entries(t.farben)) w.setProperty("--" + k.replace(/_/g, "-"), v);
  w.setProperty("--schrift-kopf", t.schrift.kopf);
  w.setProperty("--schrift-text", t.schrift.text);
  w.setProperty("--schrift-mono", t.schrift.mono);
  if (t.raster) document.body.classList.add("raster");
  document.title = t.anzeigename + " · Transkript";

  const marke = $("marke");
  if (t.logo.art === "bild") {
    const img = new Image();
    img.src = "/thema-assets/" + t.logo.datei.replace(/^assets\//, "");
    img.alt = t.anzeigename;
    // Breite UND Hoehe setzen: im Flex-Container quetscht width:auto das Logo.
    img.height = 42;
    img.width = Math.round(42 * (t.logo.seitenverhaeltnis || 3.515));
    marke.appendChild(img);
  } else {
    t.logo.teile.forEach((teil, i) => {
      const s = document.createElement("span");
      if (i === t.logo.akzent_index) s.className = "akzent";
      s.textContent = teil;
      marke.appendChild(s);
    });
  }
  $("tagline").textContent = t.tagline || "";
  // Der Stand steht immer da, egal welches Thema: welche Version mit welchem
  // Commit hier laeuft.
  $("fuss").textContent = [t.fusszeile, `southbyte-transkript ${t.stand}`].filter(Boolean).join(" · ");
}

const farbe = (sprecher) => {
  const i = SEGMENTE.length ? [...new Set(SEGMENTE.map((s) => s.sprecher))].sort().indexOf(sprecher) : 0;
  const p = THEMA.sprecherfarben;
  return p[(i < 0 ? 0 : i) % p.length];
};

/* --- Schritt 1: Datei waehlen --- */

function dateiGewaehlt(f) {
  if (!f) return;
  DATEINAME = f.name;
  $("feldtext").textContent = `${f.name} · ${(f.size / 1048576).toFixed(1)} MB`;
  $("los").disabled = false;
}

/* --- Schritt 2: Diarisierung --- */

async function auswerten() {
  const f = $("datei").files[0];
  if (!f) return;
  $("los").disabled = true;
  $("export").hidden = true;
  $("stand").textContent = "Sprecher werden getrennt …";

  // Jeder Lauf hat seinen eigenen Zustand. Startet waehrenddessen ein neuer
  // (andere Datei gewaehlt, erneut los), hoert dieser auf und raeumt nur seine
  // eigene Aufnahme weg, statt mit dem Zustand des neuen weiterzuarbeiten.
  const lauf = { kennung: null, sprache: $("sprache").value, datei: f };
  LAUF = lauf;
  let d;
  try {
    d = await ANBINDUNG.diarisieren(f, lauf);
  } catch (e) {
    if (lauf !== LAUF) return;
    $("stand").textContent = "Diarisierung fehlgeschlagen: " + e.message;
    $("los").disabled = false;
    return;
  }

  lauf.kennung = d.kennung || null;
  if (lauf !== LAUF) {
    ANBINDUNG.fertig(lauf);
    return;
  }
  SEGMENTE = d.segmente;
  NAMEN = {};
  $("stand").textContent = "";
  $("ton").src = URL.createObjectURL(f);
  // echtzeitfaktor ist Rechenzeit/Laufzeit — fuer Menschen interessant ist der
  // Kehrwert: um welchen Faktor schneller als Echtzeit.
  const schneller = d.echtzeitfaktor ? `, ${(1 / d.echtzeitfaktor).toFixed(0)}x schneller als Echtzeit` : "";
  $("kennzahlen").textContent =
    `${d.sprecher.length} Sprecher · ${SEGMENTE.length} Beitraege · ${zeit(d.dauer_s)} Laufzeit · ` +
    `${d.rechenzeit_s.toFixed(1)} s Rechenzeit${schneller}`;
  $("ergebnis").hidden = false;
  spurZeichnen(d.dauer_s);
  protokollAnlegen();
  await transkribieren(lauf);
}

/* Farbpunkt plus Name, ohne HTML-Strings. */
function sprecherMarke(sp) {
  const e = document.createElement("span");
  const punkt = document.createElement("i");
  punkt.style.background = farbe(sp);
  const name = document.createElement("b");
  name.className = "name";
  name.dataset.sprecher = sp;
  name.textContent = anzeige(sp);
  e.append(punkt, name);
  return e;
}

/* Legende mit Eingabefeld je Sprecher: der Name wirkt sofort auf Spur,
   Protokoll und alle Exporte. */
function namensfeld(sp) {
  const e = document.createElement("label");
  e.className = "benennen";
  const punkt = document.createElement("i");
  punkt.style.background = farbe(sp);
  const feld = document.createElement("input");
  feld.type = "text";
  feld.maxLength = NAME_MAX;
  feld.placeholder = sp;
  feld.value = NAMEN[sp] || "";
  feld.autocomplete = "off";
  feld.spellcheck = false;
  feld.setAttribute("aria-label", `Name für ${sp}`);
  feld.oninput = () => { NAMEN[sp] = feld.value.slice(0, NAME_MAX); namenAuffrischen(); };
  e.append(punkt, feld);
  return e;
}

function namenAuffrischen() {
  document.querySelectorAll(".name[data-sprecher]").forEach((e) => {
    e.textContent = anzeige(e.dataset.sprecher);
  });
  document.querySelectorAll(".spur .seg").forEach((b) => {
    const s = SEGMENTE[b.dataset.i];
    b.title = `${anzeige(s.sprecher)} · ${zeit(+b.dataset.von)}–${zeit(+b.dataset.bis)}`;
  });
}

function spurZeichnen(dauer) {
  const spur = $("spur"), legende = $("legende");
  spur.innerHTML = ""; legende.innerHTML = "";
  // Ein Beitrag kann laengere Pausen enthalten; die Spur zeigt nur, wo darin
  // gesprochen wird.
  SEGMENTE.forEach((s, i) => {
    (s.abschnitte || [[s.start, s.ende]]).forEach(([von, bis]) => {
      const b = document.createElement("div");
      b.className = "seg";
      b.dataset.i = i;
      b.dataset.von = von;
      b.dataset.bis = bis;
      b.style.left = (100 * von / dauer) + "%";
      b.style.width = Math.max(0.15, 100 * (bis - von) / dauer) + "%";
      b.style.background = farbe(s.sprecher);
      b.title = `${anzeige(s.sprecher)} · ${zeit(von)}–${zeit(bis)}`;
      b.onclick = () => { $("ton").currentTime = von; $("ton").play(); };
      spur.appendChild(b);
    });
  });
  alleSprecher().forEach((sp) => legende.appendChild(namensfeld(sp)));
}

/* --- Schritt 3: Segmente einzeln nachfuellen --- */

function protokollAnlegen() {
  const koerper = $("protokoll").tBodies[0];
  koerper.innerHTML = "";
  SEGMENTE.forEach((s, i) => {
    const tr = document.createElement("tr");
    tr.className = "laeuft";
    tr.id = "z" + i;
    // Zellen ueber das DOM statt innerHTML: Sprechernamen und Texte kommen vom
    // Server und werden so nie als HTML gelesen; und die Content-Security-
    // Policy erlaubt keine style-Attribute im Markup.
    // Liefert der Modelldienst den Text mit der Zeitachse, ist nichts zu tun.
    s.text = einzeilig(s.text);
    for (const [klasse, inhalt] of [["zeit", zeit(s.start)], ["wer", null], ["text", s.text || "…"]]) {
      const td = document.createElement("td");
      td.className = klasse;
      if (inhalt === null) td.appendChild(sprecherMarke(s.sprecher));
      else td.textContent = inhalt;
      tr.appendChild(td);
    }
    if (s.text) tr.className = "";
    tr.onclick = () => { $("ton").currentTime = s.start; $("ton").play(); };
    koerper.appendChild(tr);
  });
}

async function transkribieren(lauf) {
  let fehler = 0;
  const offen = SEGMENTE.map((s, i) => [s, i]).filter(([s]) => !s.text);
  if (!offen.length) {
    $("fortschritt").textContent = SEGMENTE.length
      ? `Text kam mit der Zeitachse (${SEGMENTE.length} Beiträge).` : "Keine Beiträge gefunden.";
    fertig(lauf);
    return;
  }
  // Ein neuerer Lauf hat uebernommen: nichts mehr anfragen, nichts in sein
  // Protokoll schreiben, nur die eigene Aufnahme loeschen.
  const abgeloest = () => {
    if (lauf === LAUF) return false;
    ANBINDUNG.fertig(lauf);
    return true;
  };
  for (let n = 0; n < offen.length; n++) {
    if (abgeloest()) return;
    const [s, i] = offen[n];
    $("fortschritt").textContent = `Transkription ${n + 1} von ${offen.length} …`;
    const feld = $("z" + i).querySelector(".text");
    try {
      const text = einzeilig(await ANBINDUNG.transkript(lauf, s, i));
      if (abgeloest()) return;
      s.text = text;
      feld.textContent = s.text || "—";
    } catch (e) {
      if (abgeloest()) return;
      fehler++;
      feld.textContent = "(kein Transkript: " + e.message + ")";
      feld.style.color = "var(--warnung)";
    }
    $("z" + i).classList.remove("laeuft");
  }
  $("fortschritt").textContent = fehler
    ? `Fertig, ${fehler} von ${offen.length} Segmenten ohne Transkript.`
    : `Fertig: ${offen.length} Segmente transkribiert.`;
  fertig(lauf);
}

function fertig(lauf) {
  $("export").hidden = false;
  $("los").disabled = false;
  // Die Aufnahme wird jetzt nicht mehr gebraucht.
  ANBINDUNG.fertig(lauf);
}

/* --- Export ---
   Erzeugt wird im Browser: die Daten liegen hier schon vollstaendig vor, und
   so braucht der Server keinen Zustand ueber die Sitzung hinaus. */

let DATEINAME = "protokoll";

const zeitstempel = (s, komma = ",") => {
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  const sek = Math.floor(s % 60), ms = Math.round((s % 1) * 1000);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:` +
         `${String(sek).padStart(2, "0")}${komma}${String(ms).padStart(3, "0")}`;
};

const kopf = () => {
  const d = new Date();
  return {
    quelle: DATEINAME,
    erstellt: d.toLocaleString("de-DE"),
    sprecher: alleSprecher().map(anzeige),
  };
};

/* Markdown-Sonderzeichen entschaerfen, damit Namen und Texte in einem
   Markdown-Betrachter weder formatieren noch als HTML gelesen werden. */
const mdSicher = (t) => String(t).replace(/[\\`*_[\]<>|#]/g, (z) => "\\" + z);

/* Aufeinanderfolgende Beitraege derselben Person zu einem Absatz. */
function absaetze() {
  const aus = [];
  for (const s of SEGMENTE) {
    const t = (s.text || "").trim();
    const letzter = aus[aus.length - 1];
    if (letzter && letzter.sprecher === s.sprecher) {
      if (t) letzter.text = letzter.text ? letzter.text + " " + t : t;
      letzter.ende = s.ende;
    } else {
      aus.push({ sprecher: s.sprecher, start: s.start, ende: s.ende, text: t });
    }
  }
  return aus;
}

const FORMATE = {
  txt: () => {
    const k = kopf();
    return [
      `Protokoll: ${k.quelle}`,
      `Erstellt: ${k.erstellt}`,
      `Sprecher: ${k.sprecher.join(", ")}`,
      "",
      ...SEGMENTE.map((s) => `[${zeitstempel(s.start, ".")}] ${anzeige(s.sprecher)}: ${s.text || ""}`.trimEnd()),
      "",
    ].join("\n");
  },
  md: () => {
    const k = kopf();
    // Als Gespraechsverlauf statt Tabelle: liest sich wie ein Protokoll und
    // bleibt auch bei langen Beitraegen in jedem Editor lesbar.
    return [
      `# Protokoll — ${mdSicher(k.quelle)}`,
      "",
      `*Erstellt ${k.erstellt} · ${k.sprecher.length} Sprecher · ${SEGMENTE.length} Beiträge*`,
      "",
      "## Teilnehmende",
      "",
      ...alleSprecher().map((sp) => anzeige(sp) === sp
        ? `- ${mdSicher(sp)}` : `- ${mdSicher(anzeige(sp))} (${mdSicher(sp)})`),
      "",
      "## Verlauf",
      "",
      ...absaetze().flatMap((a) => [
        `**${mdSicher(anzeige(a.sprecher))}** (${zeit(a.start)}): ${mdSicher(a.text) || "—"}`,
        "",
      ]),
    ].join("\n");
  },
  srt: () => SEGMENTE.map((s, i) =>
    `${i + 1}\n${zeitstempel(s.start)} --> ${zeitstempel(s.ende)}\n` +
    `${anzeige(s.sprecher)}: ${s.text || ""}\n`).join("\n"),
  json: () => JSON.stringify({
    ...kopf(),
    namen: Object.fromEntries(alleSprecher().map((sp) => [sp, anzeige(sp)])),
    segmente: SEGMENTE.map((s) => ({ ...s, name: anzeige(s.sprecher) })),
  }, null, 2),
};

const TYPEN = { txt: "text/plain", md: "text/markdown", srt: "application/x-subrip",
                json: "application/json" };

function herunterladen(form) {
  const blob = new Blob([FORMATE[form]()], { type: TYPEN[form] + ";charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${DATEINAME.replace(/\.[^.]+$/, "")}_protokoll.${form}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* --- Abspielposition in Spur und Protokoll mitfuehren --- */

function mitlaufen() {
  const t = $("ton").currentTime;
  const i = SEGMENTE.findIndex((s) => t >= s.start && t < s.ende);
  document.querySelectorAll(".spur .seg.aktiv").forEach((e) => e.classList.remove("aktiv"));
  if (i < 0) return;
  const b = document.querySelector(`.spur .seg[data-i="${i}"]`);
  if (b) b.classList.add("aktiv");
}

/* --- Start --- */

(async () => {
  THEMA = await ANBINDUNG.thema();
  themaAnwenden(THEMA);
  const feld = $("feld"), eingabe = $("datei");
  eingabe.onchange = () => dateiGewaehlt(eingabe.files[0]);
  feld.ondragover = (e) => { e.preventDefault(); feld.classList.add("drueber"); };
  feld.ondragleave = () => feld.classList.remove("drueber");
  feld.ondrop = (e) => {
    e.preventDefault(); feld.classList.remove("drueber");
    eingabe.files = e.dataTransfer.files;
    dateiGewaehlt(e.dataTransfer.files[0]);
  };
  $("los").onclick = auswerten;
  document.querySelectorAll("#export button").forEach((b) => {
    b.onclick = () => herunterladen(b.dataset.form);
  });
  $("ton").ontimeupdate = mitlaufen;
})();
