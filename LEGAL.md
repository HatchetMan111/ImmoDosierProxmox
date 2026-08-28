# Rechtlicher Rahmen / Legal Notice

> **Kurzfassung:** Dieses Repository liefert *nur technische Möglichkeiten*.
> Jeder Nutzer nutzt die Software in **ausschließlich eigener Verantwortung**
> und haftet selbst für Art und Umfang seiner Abrufe, seiner Datenverwendung
> und seiner daraus abgeleiteten Entscheidungen. Dies ist **keine
> Rechtsberatung**.

## 1. Keine Rechtsberatung, keine Gewähr

- Die Software ist ein selbst gehostetes Werkzeug für den privaten bzw.
  internen Gebrauch. Sie erhebt keinen Anspruch auf Vollständigkeit,
  Richtigkeit oder Aktualität der verarbeiteten Daten.
- Berechnungen (Rendite, Verkehrswert-Abweichung usw.) sind reine
  Hilfsrechnungen auf Basis **vom Nutzer selbst eingegebener** Daten und
  stellen keine Anlage-, Rechts- oder Steuerberatung dar.
- Für Schäden, die aus der Nutzung oder Nichtnutzung entstehen, haftet der
  Betreiber des Repos nicht (siehe LICENSE).

## 2. Datenquellen und deren Behandlung

### 2.1 ZVG-Portal (Zwangsversteigerungen)

- Die Inhalte des ZVG-Portals sind **amtliche Bekanntmachungen** der
  Amtsgerichte (§ 41 Abs. 1 ZVG) und damit formal öffentlich.
- Dennoch gilt: Wir laden **respektvoll** –
  - konfigurierbares Mindestintervall zwischen Anfragen (Standard: 1,5 s),
  - eindeutiger User-Agent (`ImmoDossier/x.y, self-hosted`),
  - Beachtung von `robots.txt` (abschaltbar mit klarer Warnung),
  - lokales Caching, damit keine unnötigen Wiederholabrufe entstehen.
- **Jeder Nutzer ist selbst dafür verantwortlich**, dass sein Abrufverhalten
  (Umfang, Frequenz, Abo-Auswahl) angemessen bleibt. Wer aggressive Abrufe
  konfiguriert, handelt eigenverantwortlich.

### 2.2 Kommerzielle Immobilienportale (ImmoScout24, ImmoWelt, Kleinanzeigen, …)

- Diese Software **scrapet keine kommerziellen Portale** – automatisch oder
  sonst wie. Deren Nutzungsbedingungen verbieten systematisches Auslesen;
  Verletzungen können Abmahnungen, Unterlassungsansprüche und Schadensersatz
  auslösen (Datenbankherstellerrecht, § 87b UrhG).
- Es gibt ausschließlich einen **manuellen Import**: Der Nutzer fügt selbst
  eingefügte Texte/CSV/JSON ein. Für Herkunft, Rechtmäßigkeit und
  Zugriffsbedingungen dieser Daten ist **allein der Nutzer** verantwortlich.

### 2.3 Open Data (OSM/Nominatim, Overpass, UBA, DWD, Landesgeoportale)

- Geokodierung und Umkreis-Analyse nutzen offene Dienste. Deren
  Nutzungsregeln (z. B. Nominatim-Policy: max. 1 Anfrage/s, gültiger
  User-Agent, keine Massenabfragen) sind einzuhalten und werden von der
  Software rate-limitiert.
- Karten-/Geo-Daten können der **ODbL (OpenStreetMap)** bzw. den
  Lizenzbedingungen des jeweiligen Anbieters (UBA, DWD, Länder) unterliegen.
- Deep-Links zu Lärm-/Hochwasser-/Klima-Portalen sind konfigurierbare
  URL-Vorlagen; die Aufrufbedingungen der Zielportale gelten für den Nutzer.

### 2.4 Eigene „Quellen" (Firecrawl / HTTP) – bewusst leer per Vorgabe

- Die Software enthält **kein einziges vorkonfiguriertes Immobilienportal**
  und keine portal-spezifische Auslese-Logik. Im Bereich „Quellen" legt
  **der Nutzer selbst** fest, ob und welche Seiten er mit welchem Mittel
  abfragt (Firecrawl mit eigenem API-Key oder direkter HTTP-Abruf).
- Damit übernimmt der Nutzer die **volle Verantwortung** für:
  Nutzungsbedingungen des Zielportals, Datenbankherstellerrecht (§ 87b UrhG),
  Urheberrecht an den geholten Inhalten sowie die AGB des von ihm
  eingesetzten Firecrawl-Dienstes. Beim Anlegen einer Quelle ist eine
  ausdrückliche Bestätigung erforderlich.
- Firecrawl-API-Keys werden ausschließlich **lokal** in der SQLite-Datenbank
  gespeichert und nirgendwohin übermittelt.
- Der mitgelieferte Extraktor ist generisch (JSON-LD/schema.org plus
  heuristische Textmuster); die Qualität und Verwendung der Ergebnisse
  liegt beim Nutzer.

## 3. Datenschutz

- Die Software läuft **vollständig lokal**. Daten werden in einer
  lokalen SQLite-Datenbank im Container gespeichert.
- Externe Anfragen gehen **nur** an die vom Nutzer abonnierten/aufgerufenen
  Quellen (ZVG, Nominatim, Overpass) und, falls konfiguriert, an den vom
  Nutzer selbst eingerichteten Benachrichtigungsdienst (ntfy/SMTP).
- Es erfolgt keine Übermittlung an den Betreiber dieses Repos (der
  keinen Betrieb erbringt).
- Nutzernamen/Adressen von Versteigerungsbeteiligten sind teils in den
  Bekanntmachungen enthalten; wer solche Daten lokal speichert, ist selbst
  für die DSGVO-konforme Behandlung verantwortlich.

## 4. Verantwortlichkeit beim Weitergeben

Wer die Software Dritten bereitstellt (z. B. als gehostete Instanz oder SaaS),
nimmt damit eigenständig eine kommerzielle Rolle ein und ist selbst
verantwortlich für Rechtmäßigkeit (Urheber-/Datenbankrecht, DSGVO, AGB der
angefragten Quellen). Dieses Repo ist dafür nicht vorgesehen.
