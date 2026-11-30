# FlowShift

**Software-KVM: steuere mehrere Geräte per Hotkey mit einem Satz Maus/Tastatur.**

FlowShift leitet Tastatur- und Mauseingaben per Hotkey an ein anderes Gerät im
lokalen Netz weiter und injiziert sie dort. Der **produktive Teil ist heute ein
Python-Prototyp** (Windows). Die weitergehende Video-/Monitor-Matrix ist ein
**geplantes Ziel**, aktuell noch nicht implementiert.

## Was heute wirklich funktioniert (Python-Prototyp)

- Hintergrund-Runtime + Tray-Icon: `src/python/tray.py --tray`
- Lokale React-WebGUI für Einstellungen, Clipboard-Verwaltung und Diagnose.
  Sie ist **die** Oberfläche für Einstellungen; neue Einstellungen kommen nur
  dorthin. Die frühere Tkinter-GUI (`gui.py`) ist seit `0.7.2-dev.4` entfernt
  und wird nicht mehr ausgeliefert; Geräte, Profile und Runtime-Steuerung
  laufen über die WebGUI
- Event Log der WebGUI: die letzten 500 Meldungen der Runtime mit Stufe
  (Info, Warning, Error), Art (Connection, Edge, Clipboard, Update, Web API),
  Gerät und Zeit; Filter danach plus Freitext und Zeitraum, kombinierbar, die
  Wahl bleibt nach dem Neuladen (`src/python/event_log.py`, `GET /api/logs`)
- Peer-Discovery im LAN (UDP-Broadcast je Netzwerkadapter mit der echten
  Broadcast-Adresse aus der Netzmaske, 3 s; die Antwort kommt auch auf UDP
  45781 an, das der Installer für alle Firewall-Profile freigibt; „Scan
  Network“ zeigt, über welche Adapter gesucht wurde), Verbindung per TCP
  (Port 45781); über WireGuard/Tailscale fragt „Scan Network“ zusätzlich
  direkt die Tailscale-Geräte und die Adressen der VPN-Netze ab. Findet der
  Scan nichts, erklärt die Peers-Seite warum und bietet das Adressfeld an; der
  andere PC bietet danach „Add here too“ an, „This PC“ zeigt Adresse, Port und
  Geräte-ID zum Abtippen; ein fehlgeschlagener Ping nennt die wahrscheinliche
  Ursache. Jeder Scan schreibt ins Event Log, über welche Adapter gesucht
  wurde, ob Tailscale benutzt wurde (sonst warum nicht) und was gefunden wurde
- Wiederfinden eines gekoppelten PCs (ab `0.7.6-dev.1`): ein Peer merkt sich
  jede Adresse, über die eine Verbindung klappte (LAN, Tailscale, VPN, auch
  wenn der andere PC anrief); der Verbindungsaufbau probiert die zuletzt
  funktionierende, die eingetragene, die übrigen gemerkten und zuletzt das
  Tailscale-Gerät gleichen Namens aus `tailscale status`. Die Peers-Seite
  zeigt je Peer in der Spalte „Connection“, über welche Adresse er verbunden
  ist bzw. seit wann und warum nicht; gleiche Fehlversuche stehen einmal und
  dann alle 10 Minuten zusammengefasst im Log
- Gleicher Netzweg für Suche und Verbindung (ab `0.7.8-dev.2`): die Suche
  merkt sich je gefundenem PC, auf welchem eigenen Adapter die Antwort ankam;
  Verbindung, Ping, Update-Angebot und Zwischenablage-Kanal binden zuerst an
  diesen Adapter (bzw. den zuletzt funktionierenden) und probieren sonst die
  anderen Adapter ins selbe Netz. Der Weg wird bei jeder Verbindung neu
  geprüft (zu Hause WLAN, unterwegs VPN), der PC bleibt derselbe Eintrag.
  Die Peers-Seite nennt den Adapter, Fehlschläge stehen je Adapter da, die
  Firewall wird nur vermutet, wenn kein Adapter eine Antwort bekam; zwei
  Adapter im selben Netz (z. B. WLAN und WireGuard) meldet die Diagnose
- Suche zeigt, was drüben läuft (ab `0.7.8-dev.1`): die Liste „Discovered“
  nennt je PC die FlowShift-Version und Variante (installiert, USB-Paket,
  Quellordner; ältere Versionen „unknown (older version)“) und markiert schon
  eingetragene PCs mit „Already added“ statt „Add“. Antwortet ein PC auf die
  Suche, nimmt aber keine Verbindung an, sagen Ping und Spalte „Connection“
  genau das (Suche beantwortet, Verbindung blockiert, Firewall auf dem anderen
  PC) statt „PC ist aus“; zwei eigene Adapter ins selbe Netz siehe
  „Gleicher Netzweg“ oben
- Firewall-Prüfung (ab `0.7.8-dev.1`): beim Start prüft FlowShift, ob TCP und
  UDP 45781 in allen Firewall-Profilen offen sind und keine Sperrregel für
  FlowShifts Python greift; sonst zeigt die Peers-Seite den Grund und den
  Knopf „Set up firewall“ (Windows fragt nach Administratorrechten; legt
  dieselben Regeln wie der Installer an und schaltet Sperrregeln für
  FlowShifts Python ab, ohne sie zu löschen)
- Hotkey-gesteuertes Weiterleiten von Tastatur + Maus (`SendInput`) auf Windows.
  Ab `0.7.9-dev.3` setzt der gesteuerte PC jede Mausbewegung als Position
  (echter Zeiger + Bewegung) und nicht mehr als relative Bewegung ein, so dass
  seine eigene Zeigerbeschleunigung nicht ein zweites Mal wirkt: die Maus
  fühlt sich dort an wie am steuernden PC. Ob der Zeiger die Kante zum
  Zurückwechseln erreicht hat, entscheidet der gesteuerte PC an seiner echten
  Zeigerposition; beim Wechsel steht im Event Log beider PCs die gemeldete
  gegen die aus den Bewegungen geschätzte Position
- Stabile Peer-Identität (`device_id`, sonst Endpoint) und Hotkey-Bindung ohne
  Listenindex-Drift; ein per IP eingetragener Peer bekommt seine `device_id`,
  seinen Bildschirm und Namen beim ersten Ping oder Verbindungsaufbau, Kanten
  und Hotkeys ziehen mit. Ein ausgelöster, aber verworfener Kantenwechsel
  steht als Hinweis „Edge switch did not happen“ im Dashboard
- Lokaler Control-Socket (`127.0.0.1:45782`) für GUI ↔ Runtime
- Lokale WebGUI mit Edge-Switching-Layout und Session-Status über `webgui/`.
  Nach jeder Rückkehr (Hotkey, Kante, Abbruch, Verbindungsverlust) löst
  dieselbe Kante erst wieder aus, wenn die Maus einmal `Re-arm PX` (40) von
  ihr weg war und `Re-arm MS` (400) vergangen sind, auf beiden PCs; bei der
  Rückkehr per Hotkey rückt ein Zeiger an der Kante um diesen Abstand nach
  innen, auf seinem Bildschirm. Ein so zurückgehaltener Wechsel steht einmal
  im Event Log (`edge switch ... held back`)
- Kantenübergabe ohne toten Zustand (`edge_handover.py`, `0.7.9-dev.4`): ein
  ferngesteuerter PC startet an seinen Kanten nie selbst einen Wechsel. Führt
  eine Kante dort laut seiner eigenen Anordnung zum steuernden PC, kommt die
  Maus nach Hause (`edge_home`): Steuerung endet auf beiden Seiten, der Zeiger
  steht am gegenüberliegenden Rand auf gleicher Höhe (raus nach Osten, rein im
  Westen), Klicks und Tasten wirken sofort. Sitzt jemand am gesteuerten PC
  (seine eigene Maus bewegt), wird der andere erst gestoppt, dann gewechselt.
  Ein Wachhund schaltet nach 1,5 bis 2 s auf lokal zurück, wenn unklar ist,
  wer steuert (`control watchdog: ...` im Event Log). Spiegelt die Anordnung
  des anderen PCs die eigene nicht, zeigen Peers und Display Layout einen
  Hinweis mit „Mirror arrangement“
- Beim Steuern gehen auch Tasten eines Tasten-Umlegers (z. B. Strg) und
  Touchpad-Eingaben eines Treiber-Helfers mit, dazu Maus-Seitentasten und
  seitliches Scrollen; nur FlowShifts eigene Eingaben und Touchscreen/Stift
  bleiben lokal
- Die lokale Schnittstelle (`127.0.0.1:5000`) nimmt Änderungen (jedes POST
  und DELETE) nur von der eigenen WebGUI an: lokaler Host-Kopf, Herkunft der
  WebGUI, Inhaltstyp JSON. Eine fremde Webseite im Browser kann darüber weder
  Einstellungen ändern noch Tasten einspielen oder Wheel-Aktionen auslösen
  (abgelehnt mit 403/415 und Logzeile `web_api rejected ... reason=...`).
  Jede Route hat zusätzlich eine Größengrenze für den Inhalt (Aktionen und
  Wheel 16 KiB, sonst 64 KiB; sonst 413), geprüft vor dem Lesen
- Profilbezogene Clipboard-Historie für Text, HTML, Dateien/Batches, Bilder und
  animierte GIF-Vorschauen; im Overlay und im WebGUI-Tab lassen sich mehrere
  Einträge markieren (Kästchen, Strg-/Umschalt-Klick, Alle/Umkehren/Keine)
  und sofort ohne Rückfrage löschen; „Alle“ nimmt jeden Eintrag mit,
  Recent und angepinnte. Das zuletzt Kopierte steht oben. Jeder Eintrag mit
  kopierten Dateien hat die Knöpfe „Full path“, „Folder path“, „File name“,
  „Root name“ und „Relative path“: sie legen genau das als Text in die
  Windows-Zwischenablage (je Datei eine Zeile, jeder Ordner einmal), ohne
  einen neuen Eintrag anzulegen; „Set“ legt wie bisher die Dateien selbst
  hinein. Voller Pfad und Ordnerpfad gibt es nur für Dateien, die auf diesem
  PC kopiert wurden.
  Unter Settings > Clipboard sind zwei Schalter getrennt: „Share clipboard
  while connected“ (das aktuell Kopierte und jede neue Kopie) und „Sync
  clipboard history on connect“ (ältere Einträge, die der andere PC noch
  nicht hat). Der Verlaufsabgleich läuft im Hintergrund in kleinen Portionen
  (höchstens 4 Einträge / 2 MiB), pausiert, solange ein PC gesteuert wird oder
  die Vorschau läuft, versucht einen Eintrag höchstens dreimal mit wachsendem
  Abstand und beendet nie die Steuerung; darunter steht, wie viel noch
  aussteht.
  Dateikarten zeigen je Datei eine kleine Vorschau: Bilder als Miniatur,
  GIF/APNG/animiertes WebP bewegt (immer oder nur beim Überfahren,
  einstellbar), Videos mit Standbild und kurzer stummer Vorschau beim
  Überfahren, sonst das Windows-Symbol des Dateityps; mehrere Dateien als
  Reihe mit „+N“, fehlende oder gesperrte Dateien neutral. Die Vorschauen
  entstehen im Hintergrund und liegen in einem begrenzten Zwischenspeicher
  (`%ProgramData%\FlowShift\clipboard\previews`). Kopierte Grafiken ohne
  Datei (im Browser „Bild kopieren“, Ausschnitt aus einem Programm) zeigen
  ihre Miniatur genauso, Transparenz bleibt erhalten; FlowShift bewahrt dafür
  das PNG der Zwischenablage (sonst die Bitmap) und legt beim Kopieren aus
  dem Clipboard wieder PNG und Bitmap ab, so dass auch Paint es einfügt.
  Liegt nur HTML mit einer Bildadresse vor, erscheint das neutrale Symbol;
  aus dem Netz wird nichts nachgeladen
- Datei-Transfer V2 (`clipboard_stream_v2`, ab 0.6.0 zwischen zwei 0.6.0-Peers):
  Dateien und Ordner werden ohne ZIP/Base64 als Rohdaten über einen eigenen
  Datenkanal gestreamt, mit persistenten Journalen und Fortsetzung nach
  Verbindungsabbruch oder Neustart (Sender, Empfänger oder beide) sowie einem
  gemeinsamen, pro Datei SHA-256-adressierten Objektspeicher; ältere Peers
  nutzen weiterhin den bisherigen ZIP-Pfad
- Isolierter, wiederverwendbarer React-Overlay-Host (`pywebview` + WebView2) mit
  authentifizierter Named-Pipe-IPC, DPI-/Multi-Monitor-Platzierung und
  Crash-Recovery. `Ctrl+Alt+V` (in den Einstellungen änderbar) bzw. `Ctrl+Win+V`
  öffnen die Clipboard-History am Cursor; ist ein Kürzel schon von Windows oder
  einem anderen Programm belegt, meldet FlowShift das im Tray, im Dashboard und
  bei der jeweiligen Einstellung samt Kürzel, das stattdessen geht (rot nur bei
  eingeschalteten Funktionen; das zusätzliche `Ctrl+Win+V` erscheint als
  neutraler grauer Hinweis, Win+V nur bei eingeschaltetem Abfangen); das
  eine Command-Wheel-Kürzel (genau eines, Standard `Ctrl+Rechtsklick`; geleert
  öffnet nur noch `Ctrl+Rechtsklick` auf das Tray-Symbol das Wheel, die WebGUI
  sagt das und fragt vor dem Speichern; „Save Settings“ speichert eine
  Wheel-Änderung mit) öffnet das konfigurierbare Command Wheel
  als runden Ring um den Mauszeiger: nur die Felder sind sichtbar, Mitte und
  Ecken bleiben durchsichtig. Jedes Kürzel (Command Wheel, Clipboard-Overlay,
  Umschalten zu einem Peer, Rückkehr) ist eine Taste oder eine Maustaste
  (links, rechts, Mitte, Seitentasten, Mausrad) mit Strg/Alt/Umschalt/Win,
  lässt sich in der WebGUI per Drücken aufnehmen und leeren; doppelt
  vergebene Kürzel werden gemeldet (`docs/hotkey-config.md`). Ein gespeichertes
  Kürzel bleibt nach dem Neuladen stehen; belegt Windows oder ein anderes
  Programm die Kombination, bleibt es trotzdem gespeichert und die WebGUI sagt
  direkt beim Speichern-Knopf, dass und warum es nicht aktiv ist. Wie im Spiel:
  ein Wheel-Kürzel (Taste oder Maustaste) halten, in Richtung eines Feldes
  wischen und loslassen führt es aus (Loslassen in der Mitte schließt ohne
  Aktion); kurz antippen öffnet das Wheel zum Klicken. Schwelle und beide
  Arten sind unter Einstellungen > Command Wheel einstellbar. Beide Overlays bleiben offen, bis `Escape`, ein
  Klick außerhalb, ein Fensterwechsel oder eine Aktion sie schließt; der Grund
  steht als `overlay_hidden reason=...` im Log. Klicks im Clipboard-Fenster
  (auch in die Suche) schließen es nie; verschoben wird es an Griff, Kopf,
  Reiterzeile oder Fußzeile, und es bleibt liegen, wo die Maustaste
  losgelassen wird.
- Remote-Vorschau (ab `0.7.7-dev.1` mit Bild): unter Einstellungen > Remote
  Preview lassen sich Schalter, Bildrate, Breite, Monitor, Ausschnitt um den
  Mauszeiger, Fensterecke und -breite speichern. Nach einem Wechsel (Hotkey
  oder Bildschirmrand) erscheint der Bildschirm des anderen PCs in einem
  kleinen Fenster in der gewählten Ecke des Monitors, an dem die Maus
  hinausging; bei der Rückkehr verschwindet es. Das Fenster nimmt nie den
  Fokus und lässt jeden Klick durch. Der andere PC nimmt den Monitor mit
  seiner Maus auf; ab `0.7.9-dev.3` schickt er seine echte Mausposition
  getrennt von den Bildern bei jeder Bewegung, und der steuernde PC legt einen
  großen Pfeil sofort über das Bild (ältere PCs zeichnen ihn ins Bild). Er
  skaliert auf die Breite,
  kodiert JPEG und sendet nur bei Änderung, über die bestehende Verbindung
  (kein neuer Port), höchstens 2 Bilder unbestätigt unterwegs: bei langsamer
  Leitung fallen Bilder aus, statt sich zu stauen. Voraussetzung: beide PCs
  mit `0.7.7` oder neuer, Schalter auf beiden an, gekoppelt (Geräte-ID in der
  Geräteliste; ein von Hand eingetragener PC bekommt sie bei der ersten
  Verbindung). Warum keine Vorschau kommt (älterer PC, Schalter aus, nicht
  gekoppelt, Sperrbildschirm, Fenster geht nicht), steht in Klartext unter
  Remote Preview, auf dem Dashboard (Karte „Remote Preview“) und im Event Log
  (Filter Connection). „Run self-test“ prüft ohne zweiten PC Aufnahme,
  Kodierung, Übertragung durch den Verbindungscode (Loopback), das
  Vorschaufenster (2 Sekunden) und die Anzeige im Browser, Ergebnis je
  Schritt. Details: [docs/protocol.md](docs/protocol.md).
- Seite „Event Log“ der WebGUI (ab `0.7.2-dev.2`): zeigt die Zeilen von
  `flowshift.log` ab INFO (INFO, WARN, ERROR) sofort beim Entstehen, dazu die
  letzten 500 aus der Zeit vor dem Öffnen der Seite. WARN ist orange, ERROR
  rot; die Filter (ab `0.7.2-dev.4`) siehe oben, „Also internal events“
  zeigt zusätzlich die internen Statusereignisse. Häufige technische
  Meldungen stehen zusätzlich als Satz in einfachen Worten darüber (z. B.
  `edge_enter rejected: invalid_target` -> „The other PC refused the edge
  switch because it is not paired by device ID …“). „Open log folder“ öffnet
  den Ordner von `flowshift.log` im Explorer; der Pfad steht daneben. DEBUG
  und die Abfragen der WebGUI bleiben nur in der Datei.

Details: [src/python/README.md](src/python/README.md).

> Entwickler-Build der WebGUI: `cd webgui && npm ci --include=dev && npm run build`.
> Das Release-Setup enthält die vorgebauten Assets; Node.js und Vite werden auf
> Zielsystemen nicht benötigt.

## Installation (Windows)

Empfohlen: [FlowShift-Setup.exe](https://github.com/CryseXIII/flowshift/releases/latest/download/FlowShift-Setup.exe)
aus dem neuesten stabilen GitHub Release herunterladen und starten. Das Setup
fragt einmal UAC, installiert nach `%ProgramFiles%\FlowShift`, hält Config/Logs
unter `%ProgramData%\FlowShift`, legt Verknüpfungen an und registriert einen
**Autostart in der interaktiven Nutzer-Session** (Scheduled Task, kein
Session-0-Dienst).

„Auto-start with Windows“ im Tray-Menü und der Schalter unter Settings →
Management sind dieselbe Einstellung (`src/python/autostart.py`): beide lesen
den echten Zustand in Windows und schalten ihn sofort beim Umschalten, ohne
„Save Settings“. Aus heißt: der Anmelde-Auslöser der Aufgabe `FlowShift` ist
abgeschaltet; die Aufgabe bleibt, damit Desktop-Verknüpfung und Updater
FlowShift weiter starten, und ein Update behält die Wahl. Ein alter
HKCU-`Run`-Eintrag früherer Versionen wird beim Umschalten entfernt. Lehnt
Windows ab (FlowShift ohne Administratorrechte gestartet), sagt FlowShift das
und der Haken bzw. Schalter zeigt weiter den echten Zustand.

Tray-Menü (Rechtsklick auf das Symbol): Clipboard, Web GUI, Open FlowShift
Directory (Programmordner), Open Data Directory (`%ProgramData%\FlowShift` mit
`config.json` und `logs\`), Auto-start with Windows, Exit.

Das erste Release ist nicht code-signiert und kann deshalb eine Windows
SmartScreen-Warnung auslösen. SHA-256 steht im Release unter `SHA256SUMS.txt`.

64-Bit-CPython 3.11 bis 3.15 wird unterstützt; bei Bedarf lädt das Setup den
offiziellen Python-3.15.1-Installer herunter, prüft dessen SHA-256 und installiert
ihn oder verwendet eine vorhandene kompatible Installation. Ein vorhandenes
passendes Python wird immer zuerst genommen; heruntergeladen wird nur, wenn
keines antwortet, und vorher steht im Fenster, was wohin installiert wird. Jeder
geprüfte Python-Kandidat steht mit Pfad, Exit-Code und Ausgabe in
`%ProgramData%\FlowShift\logs\install.log`. Bricht die Installation ab, bevor
Programmdateien ersetzt werden, läuft die alte Version unverändert weiter; das
steht am Ende in der Zeile `Status :`.
Die venv liegt unter
`%ProgramFiles%\FlowShift\.venv` und die Scheduled Task nutzt `pythonw.exe` aus
dieser venv. Das Setup deployt nur die vorgebaute WebGUI nach
`%ProgramFiles%\FlowShift\webgui`. Die Python-Abhängigkeiten enthalten Pillow und
`pywebview==6.2.1`; der Installer prüft außerdem den Microsoft WebView2 Evergreen
Runtime und installiert ihn bei Bedarf. WebView2 ist eine geteilte
Systemkomponente und wird von FlowShift nicht deinstalliert.

Alternativ installiert `install_flowshift.bat` aus einem Source-Checkout alles in
einem Rutsch: Programm **und** WebGUI (Pflichtbestandteil, kein Zusatz). Die
WebGUI kommt aus dem vorgebauten, mit `VERSION` gestempelten `webgui/dist`; nur
wenn es fehlt oder zu einer anderen Version gehört und Node.js 24+ schon
installiert ist, baut der interne Baustein `install_webgui.ps1` es neu.

### USB-Stick-Paket für andere PCs (ab `0.7.0-dev.53`)

Für PCs ohne Git, ohne Node.js und ohne Zugang zu Forgejo:

1. Auf dem eigenen PC (Kanal „Development“) in der WebGUI unter
   **Settings → Software Update** auf **Create USB package** klicken. Nach ein
   paar Minuten steht dort „Saved: …\Downloads\FlowShift-0.7.0-dev.53-usb.zip“.
   Das ZIP enthält genau die hier installierte Version samt fertiger WebGUI.
2. Das ZIP auf den USB-Stick kopieren.
3. Auf dem anderen PC das ZIP entpacken und im entpackten Ordner
   `install_flowshift.bat` doppelklicken, die Windows-Abfrage bestätigen.
   Fertig. Ist dort schon ein älteres FlowShift installiert, wird es mit
   demselben Doppelklick aktualisiert (gleiche Sperre, gleicher Rückfall auf die
   alte Version bei einem Fehler wie bei jeder Installation; Einstellungen
   bleiben).

Was im Paket steckt und warum: Das Paket enthält außer Programm und WebGUI den
offiziellen Python-Installer (dieselbe Version und SHA-256 wie im Installer),
pip und alle Python-Pakete als fertige Windows-Dateien für jede unterstützte
Python-Version, für die es sie gibt. So braucht der Ziel-PC **kein Internet**:
Hat er kein passendes Python, installiert der Installer das mitgelieferte;
Pakete kommen nur aus dem Paket (`--no-index`), jede Datei wird vorher gegen
die SHA-256 in `offline\usb_package.json` geprüft. Das macht das ZIP größer
(rund 70–100 MB), ist aber auf einem Stick egal und verhindert Abbrüche
mitten in der Installation. Nicht im Paket ist die Microsoft-WebView2-Laufzeit
(150 MB, in Windows 11 und aktuellem Windows 10 schon vorhanden); fehlt sie,
versucht der Installer sie herunterzuladen und sagt sonst klar, dass der PC
einmal ans Internet muss.

Wenn der Python-Download beim Erstellen scheitert (ab `0.7.0-dev.55`): FlowShift
lädt den Python-Installer automatisch ein zweites Mal. Klappt auch das nicht,
nennt die Meldung die Ursache (Abbruch der Verbindung, Webseite eines
Proxys/Filters statt der Datei, Virenscanner hat die Datei verändert, falsche
Bytes), die erwartete und die erhaltene Größe und SHA-256, HTTP-Status und
Dateityp sowie den Pfad zu `flowshift.log` mit allen Einzelheiten. Ausweg ohne
Abschalten der Prüfung: den Link `python-3.15.1-amd64.exe` unter der Meldung
anklicken, die Datei im Browser in den Ordner „Downloads“ speichern und
**Use downloaded Python installer** klicken. FlowShift prüft die Datei mit
derselben SHA-256 (auch „python-3.15.1-amd64 (1).exe“ wird gefunden) und lehnt
eine falsche ab. pip und die Python-Pakete werden bei einem Fehler ebenfalls
einmal neu geladen; eine Proxy-Seite unter Paketnamen wird erkannt.

Pakete, die es nur als Quellcode gibt (ab `0.7.0-dev.56`): FlowShift fragt vor
dem Download bei PyPI nach, ob es für jedes Paket aus `requirements.txt` eine
fertige Windows-Datei für jede unterstützte Python-Version gibt. `proxy-tools`
(braucht pywebview) gibt es nur als Quellcode; es wird beim Erstellen auf dem
Entwicklungs-PC einmal zu einer fertigen Datei gebaut (der Quellcode wird
vorher gegen die SHA-256 in `requirements.txt` geprüft) und in jedes
Python-Paketset gelegt. Ihre SHA-256 steht zusätzlich in
`offline\requirements-offline.txt`, mit der der Ziel-PC ohne Internet und ohne
Compiler installiert. Fehlt für ein Paket wirklich etwas, nennt die Meldung das
Paket mit Version und sagt, ob ein neuer Versuch hilft (Netz) oder ob die
Meldung gemeldet werden muss (FlowShift braucht eine andere Version).

Ein so installierter PC steht auf dem Kanal **Stable (GitHub)** und fragt nie
Forgejo. Seine installierte Version ist oft neuer als die letzte
GitHub-Version; dann ist nichts zu tun, FlowShift installiert nie eine ältere
Version (steht so auch unter Software Update).

Installieren über eine ältere Installation ist ein Upgrade ohne vorheriges
Deinstallieren: ein laufendes FlowShift wird beendet und danach wieder
gestartet, alte Programm- und WebGUI-Dateien werden ersetzt (die alte WebGUI
wird komplett entfernt), `config.json`, Clipboard-Verlauf und Logs in
`%ProgramData%\FlowShift` bleiben. Außer der Windows-Abfrage für Adminrechte
fragt der Installer nichts; `-Interactive` schaltet Rückfragen ein. Am Ende
prüft er, dass die laufende Runtime dieselbe `VERSION` meldet wie die WebGUI und
`index.html` sowie `overlay.html` ausliefert, und nennt sonst genau, was fehlt.

Passt die WebGUI nicht zum Programm (fehlende `overlay.html`, andere oder keine
`VERSION`), meldet die Runtime das selbst per Tray-Hinweis und im
WebGUI-Dashboard. Ohne `overlay.html` startet sie den Overlay-Host gar nicht
erst; scheitert der Host-Start aus anderen Gründen, wächst der Abstand zwischen
den Versuchen (1 s bis 60 s), nach fünf Fehlversuchen pausiert sie zehn Minuten
und meldet das.

## Updates

Unter WebGUI → Settings → Software Update stehen drei Policies bereit:
`notify` (nur melden), `download` (selbst herunterladen) und `install` (selbst
herunterladen und installieren), dazu zwei Kanäle:

- **Übersicht oben** (ab `0.7.9-dev.6`, Viktor 30.11.): die installierte
  Version in Klartext („Development state 5 on the way to 0.7.8“ bzw.
  „Release 0.7.8“), welcher Kanal gilt und „Last installed“, darunter EINE
  Liste der Quellen nebeneinander: GitHub (Stable), Forgejo (Development) und
  verbundene PCs, je Quelle was sie anbietet, ob das neuer ist und warum,
  letzte Prüfung, letzter Fehler in einfachen Worten und ihre Einstellung
  (Policy des gefolgten Kanals, „Follow GitHub/Forgejo“ beim anderen Kanal,
  Policy und Haken „Also accept development versions“ der verbundenen PCs).
  Darunter ein einziger Ablauf **Check**, **Download**, **Install** für alle
  Quellen: das beste Angebot ist vorgewählt, ein anderes per Runde-Knopf
  wählbar; das Angebot eines verbundenen PCs nutzt dieselben Knöpfe. Darunter
  der Update-Verlauf. Versionsregel: `0.7.8-dev.N` sind Vorabstände auf dem
  Weg zu `0.7.8`, die Veröffentlichung `0.7.8` ist neuer als alle, danach
  kommt `0.7.9-dev.1`. Ein PC auf Development bekommt eine Veröffentlichung
  von einem verbundenen PC nur, wenn sie wirklich neuer ist, und bleibt danach
  auf Development.

- **Stable** (Voreinstellung jeder neuen Installation): nur stabile Versionen
  aus GitHub `releases/latest`. Das ist der Weg für alle Rechner außer Viktors
  Entwicklungs-Laptops: Der Rechner braucht dafür **kein Git, kein Node.js und
  keinen Forgejo-Zugang**, nur Internet. Ein laufendes FlowShift schaut beim
  Start und danach alle 6 Stunden bei GitHub nach, also auch ohne Neustart.
  Wer `install` gewählt hat, bekommt die neue Version von selbst; bei `notify`
  geht man auf Settings → Software Update und klickt nacheinander **Check**,
  **Download**, **Install**. Die drei Schritte stehen dort sichtbar mit
  Haken (fertig), Kreuz (Fehler) oder Pfeil (als Nächstes dran); nach jedem
  Klick erscheint, was herausgekommen ist (z. B. „Check finished: FlowShift
  0.7.0 is available“) oder in einfachen Worten, was schiefging und was zu tun
  ist (z. B. kein Internet). Beim Installieren schließt sich FlowShift, startet
  nach etwa einer Minute neu und die Seite verbindet sich von selbst wieder.
  Ein Rechner, der einmal eine Entwicklungsversion hatte (`0.7.0-dev.N`),
  kommt über Stable ebenfalls auf die nächste stabile Version (`0.7.0`).
  Vorabversionen (Pre-Releases) installiert Stable nie. Dass das für alte
  Stände (ab `0.7.1-dev.6`, auch aus einem USB-Paket installiert) so bleibt,
  prüft `src/python/test_update_old_clients.py`: Es nimmt den Updater-Code
  dieser Stände aus der Git-Historie und lässt Prüfen, Herunterladen und
  Übergabe gegen ein Release laufen, das mit den heutigen Werkzeugen gebaut
  ist; der Release-Bau führt es aus. Am 28.11. live gegen `v0.7.7`
  nachgestellt: `0.7.1-dev.6` findet, lädt und übergibt `0.7.7` fehlerfrei.
  Läuft FlowShift ohne Administratorrechte (nicht über seine Autostart-Aufgabe
  gestartet oder ein Windows-Konto ohne Adminrechte), endet jede Installation
  mit „no administrator rights“; ab `0.7.8-dev.4` sagt die Seite das schon vor
  dem ersten Versuch. Ein FlowShift, das direkt aus einem entpackten
  USB-Ordner läuft, wird als solches benannt, mit dem einen Schritt, der hilft
  (`install_flowshift.bat` in diesem Ordner doppelklicken).
- **Update-Zustand der anderen PCs** (ab `0.7.8-dev.4`, Viktor 28.11.): Jeder
  gekoppelte PC meldet über die Verbindung, wie es um seine eigenen Updates
  steht: Version, Kanal, Installationsart (installiert, USB-Paket),
  automatische Updates, letzte Prüfung, gefundene Version und das letzte
  Problem in einfachen Worten. Settings → Software Update zeigt das im Kasten
  **Update state of the other PCs**; niemand muss mehr zum anderen PC laufen.
  Ältere PCs melden es nicht; ihre Zeile nennt dann nur ihre Version.
- **Update-Verlauf und „Last installed“** (ab `0.7.9-dev.5`, Viktor 30.11.):
  Jeder PC führt `%ProgramData%\FlowShift\updates\update_history.json` (die
  letzten 200 Schritte) und zeigt unter Software Update **Last installed**
  (Version, wann, woher: GitHub, Forgejo, der andere PC mit Namen oder von
  Hand per Setup.exe, Installationsskript oder USB-Paket) und die Liste
  **Update history**: Angebot erhalten oder abgelehnt (mit Grund),
  übertragen, Installation gestartet, installiert oder fehlgeschlagen; am
  sendenden PC angeboten, vom anderen PC abgelehnt, übertragen, dort
  installiert. Wechselt die Version ohne einen dieser Schritte, steht beim
  nächsten Start „unknown source“ im Verlauf: kein stilles Installieren ohne
  Eintrag. Der andere PC sieht „Last installed there“ im Kasten oben.
- **Genaue Fehlermeldung beim GitHub-Check** (ab `0.7.9-dev.5`): Der Check ruft
  `api.github.com` (neuestes Release), dann `github.com` und die GitHub-Dateiablage
  (`release-assets.githubusercontent.com` bzw. `objects.githubusercontent.com`)
  für die Update-Beschreibung und das Setup auf. Ein Fehler nennt die Adresse
  und die Art: DNS-Server antwortet nicht (zu Hause: läuft der Pi-hole?),
  Name unbekannt, DNS-Filter (Name zeigt auf `0.0.0.0`, z. B. Pi-hole-Sperre),
  TLS (Zertifikat nicht vertrauenswürdig, meist ein Programm, das HTTPS
  prüft), Zeitüberschreitung, Proxy, abgebrochen, GitHub-Limit von 60 Abfragen
  pro Stunde ohne Anmeldung (mit Uhrzeit, wann es wieder geht). Nach einem
  Netzfehler prüft FlowShift von selbst wieder: nach 2, 5, 15 und 30 Minuten,
  danach stündlich, bis es klappt.
- **Development**: jeder gemergte Stand aus dem eigenen Forgejo
  (`private-platform/flowshift`, Zweig `main`). Es gibt kein eigenes Paket:
  FlowShift liest alle 15 Minuten (und sofort nach einem Kanalwechsel) den
  neuesten Commit von `main` und dessen `VERSION`. Ist sie neuer, lädt es das
  Quellarchiv genau dieses Commits, prüft es (Commit-ID im ZIP, keine Pfade
  außerhalb des Archivs, `VERSION`) und installiert es nach der gewählten
  Policy mit dem darin enthaltenen `install_flowshift.ps1`, mit Rückfall auf
  die alte Version bei Fehlern. Kein Git, kein Herunterladen oder Entpacken von
  Hand. Nur für Viktors eigene Rechner gedacht. Wechselt man zurück auf
  Stable, zeigt die Seite keine Forgejo-Fehler mehr, sondern prüft sofort
  GitHub. Weil `webgui/dist` nicht im Repo liegt, baut die Installation die WebGUI
  selbst; dafür muss Node.js 24 oder neuer (LTS) auf dem PC sein, sonst meldet
  die Seite das, bevor FlowShift angehalten wird. Forgejo ist nur im eigenen
  Netz oder per VPN erreichbar; ohne Verbindung wird die Prüfung still
  übersprungen und die Seite zeigt „Forgejo is not reachable“ mit der letzten
  erfolgreichen Prüfung. Der Zugang (ein Forgejo-Token mit Lesezugriff auf das
  Repo) wird einmal in der WebGUI eingegeben und liegt in der
  Windows-Anmeldeinformationsverwaltung (`FlowShift:forgejo-update`), nie in
  `config.json`, im Repo oder in Skripten. Ein Stand, dessen Installation
  fehlschlug und zurückgerollt wurde, wird nicht automatisch erneut versucht.
  Protokoll: `%ProgramData%\FlowShift\logs\update.log` und `install.log`.
  Scheitert eine Installation, läuft die bisherige Version weiter und
  „Software Update“ erklärt in einfachen Worten, was passiert ist und was zu
  tun ist. FlowShift `0.7.0-dev.29`/`dev.30` scheitern beim Ersetzen von
  `C:\Program Files\FlowShift` („Zugriff verweigert“, der Updater lief im
  Programmordner): einmal `0.7.0-dev.31` oder neuer von Hand installieren,
  danach läuft das Update von selbst.
- Nie zwei Installationen gleichzeitig (ab `0.7.0-dev.35`): Handinstallation,
  Update und Deinstallation teilen sich eine Sperre
  (`%ProgramData%\FlowShift\updates\install.lock`). Eine Handinstallation
  während eines Updates wartet, bis es fertig ist; ein Update während einer
  Handinstallation ändert nichts und versucht es bei der nächsten regulären
  Prüfung. Der Installer kopiert und prüft die neuen Dateien zuerst in
  `C:\Program Files\FlowShift.staging` und tauscht den Programmordner erst
  danach; der alte Ordner bleibt (`FlowShift.previous` bzw.
  `FlowShift.rollback-<version>`), bis die neue Version läuft, und kommt bei
  einem Fehler zurück. Geht auch das nicht, sagt eine Windows-Meldung, wo die
  alte Version liegt und was zu tun ist. Nach einer Handinstallation
  aktualisiert sich FlowShift erst bei der nächsten regulären Prüfung (15
  Minuten später); installiert man aus einem älteren Ordner, meldet der
  Installer die neuere Version.
- **Installieren über ein laufendes FlowShift** (ab `0.7.9-dev.5`, Viktor
  30.11.: über `0.7.1-dev.6` waren vier Läufe nötig): Ein Lauf genügt. Der
  Installer (auch Setup.exe) bittet FlowShift ums Beenden, stoppt die
  Autostart-Aufgabe, beendet danach jeden FlowShift-Prozess samt
  Kindprozessen (Overlay, WebView2), auch ein FlowShift aus einem entpackten
  USB-Ordner, und wartet höchstens 60 Sekunden, bis die Ports 45781/45782 und
  der WebGUI-Port frei sind. TIME_WAIT-Reste alter Verbindungen zählen nicht
  mehr als „belegt“ (das war die Ursache). Hält ein anderes Programm Dateien
  des Programmordners offen, nennt `install.log` es mit PID und Namen. Ein
  zweiter Lauf direkt danach ist gefahrlos.
- **Updates von verbundenen Geräten** (ab `0.7.1-dev.2`, Viktor 25.11.): Sind
  zwei gekoppelte FlowShift-PCs verbunden, bietet der PC mit der höheren
  Version dem anderen sein installiertes Programm an (Programmdateien und
  fertige WebGUI, mit Liste aller Dateien samt SHA-256). Der PC mit der
  niedrigeren Version entscheidet unter Settings → Software Update in der
  Zeile des verbundenen PCs in der Quellenliste, mit denselben drei Stufen:
  `notify` (**Voreinstellung**: nur anzeigen, übertragen wird erst nach Klick
  auf **Download** oder **Install** (installieren und neu starten) im
  gemeinsamen Ablauf; Details im Kasten „Connected PCs: details“), `download` (selbst holen und
  prüfen, Installieren per Klick) und `install` (selbst holen, prüfen,
  installieren und FlowShift neu starten). Wer Viktors Wunsch „wird
  geupdatet und neu gestartet“ will, stellt diese eine Auswahl auf
  „Download, install and restart automatically“ (wird sofort gespeichert). Regeln:
  nur Geräte aus der eigenen Geräteliste (mit Geräte-ID) zählen, das Paket
  wird über die dort eingetragene Adresse geholt und das Gegenüber muss mit
  derselben Geräte-ID antworten; Angebote von Geräten ohne Eintrag mit
  Geräte-ID werden nie geholt, die Seite sagt dann, dass das Gerät per
  „Scan Network“ unter Peers (auf beiden PCs) eingetragen werden muss. Nur echt neuere Versionen, nie ein Downgrade. Ein PC auf
  Stable nimmt eine Entwicklungsversion (`X.Y.Z-dev.N`) nur mit dem Haken
  „Also accept development versions“ an (für Viktors eigene Zweitrechner,
  nicht für fremde PCs); auf Development immer. Die Übertragung läuft über
  eine zweite kurze Verbindung zum vorhandenen FlowShift-Port (kein neuer
  Port), setzt nach einem Abbruch dort fort, wo sie stand, und lässt sich
  abbrechen. Vor der Installation wird geprüft: ganze Datei mit Größe und
  SHA-256 aus dem Angebot, jede Datei im ZIP gegen `peer_package.json`
  (nichts fehlt, nichts zusätzlich, keine unsicheren Pfade), `VERSION` und
  WebGUI-Stempel gleich der angebotenen Version. Installiert wird über
  denselben Updater wie jedes andere Update (Sperre, Rückfall auf die alte
  Version). Bei `install` sagt FlowShift eine Minute vorher per
  Tray-Meldung und auf der Seite Bescheid (abbrechbar) und startet nie
  während einer Übertragung, Zwischenablage-Aktion oder Weiterleitung neu.
  Was passiert ist, steht danach auf der Seite („What happened“, letzte
  Aktualisierung von welchem Gerät) sowie in `flowshift.log` und
  `update.log`. Grenzen: Die Prüfsummen beweisen, dass das Paket vollständig
  und unverändert ankam, nicht wer es gebaut hat; bis zur abgesicherten
  Kopplung ([Karte 722](http://kanban.thegoodhunter.vps/tasks/722)) könnte ein
  Gerät im selben Netz, das Adresse und Geräte-ID eines gekoppelten PCs
  vortäuscht, ein Paket anbieten. Deshalb ist `notify` voreingestellt. Ein PC
  bekommt diese Funktion selbst erst, wenn er einmal `0.7.1-dev.2` oder neuer
  hat (USB-Paket oder Update); danach ist nie wieder ein Stick nötig.
- **Beide PCs von einem Platz aus aktualisieren** (ab `0.7.8-dev.5`, Viktor
  28.11.): Am PC mit der älteren Version unter Settings → Software Update
  einmal **Always accept updates from <PC>** klicken (nur für ein Gerät aus
  der eigenen Geräteliste mit Geräte-ID; nimmt auch dessen
  Entwicklungsversionen; **Stop** nimmt es zurück). Danach holt und prüft
  dieser PC jede neuere Version von dort selbst, und am anbietenden PC zeigt
  das Dashboard **Install update on <PC> now**: ein Klick startet die
  Installation dort (Tray-Meldung 15 s vorher, nie während einer
  Übertragung, Zwischenablage-Aktion oder Weiterleitung), Fortschritt und
  Ergebnis („Connected again, version Y“ oder der Fehlergrund) stehen in
  derselben Zeile. Ohne diese einmalige Zustimmung bleibt es beim Angebot.
  Jedes Angebot wird jetzt beantwortet; das Dashboard des anbietenden PCs
  sagt, was dort passiert: wartet auf einen Klick, nicht gekoppelt (mit dem
  fehlenden Klick: „Add“ bei der Kopplungsanfrage oder „Ping“ beim
  Adress-Eintrag), keine Entwicklungsversionen, oder bei einem PC vor
  `0.7.8-dev.5` nach 20 s „no answer“ mit den wahrscheinlichen Gründen. Ein
  Eintrag, der nur per Adresse angelegt wurde, übernimmt die Geräte-ID,
  sobald diese Adresse selbst damit antwortet (eigene Verbindung, Ping oder
  eine Prüfung, die ein eingehender Anruf des anderen PCs auslöst); Name und
  Adresse des Anrufers allein werten nie auf. Grenze wie oben: bis zur
  abgesicherten Kopplung ([Karte 722](http://kanban.thegoodhunter.vps/tasks/722))
  vertraut die Zustimmung einem Gerät mit dieser Adresse und Geräte-ID.
- **Ablauf und Anzeige beim Update eines verbundenen PCs** (ab `0.7.1-dev.4`,
  Viktor 25.11. 17:34), in einfachen Worten am Beispiel PC 1 (neue Version)
  und PC 2 (ältere Version):
  1. Sobald sich PC 1 und PC 2 sehen (beim Verbinden, nicht erst am
     Bildschirmrand), vergleichen sie die Versionen. Hat sich PC 1 gerade
     selbst aktualisiert, bietet er PC 2 die neue Version nach dem
     Wiederverbinden von selbst an; was PC 2 damit macht, bestimmt dessen
     Einstellung (siehe oben).
  2. Auf PC 1 steht im Dashboard bei PC 2 jeweils der Zustand: „Older version
     X“, „Update is being transferred (N %)“, „Update waits until you are back
     on this PC“, „Is being installed“, „Restarts (connection gone for about
     90 s)“, „Connected again, version Y“ oder „Update failed: Grund; runs on
     with X“. Dazu eine kurze Tray-Meldung, wenn das Update beginnt und wenn
     PC 2 wieder da ist.
  3. Solange du von PC 1 aus PC 2 steuerst, startet PC 2 nicht neu: die
     Installation wartet, bis du wieder auf PC 1 bist. Willst du während der
     Installation oder des Neustarts zu PC 2 wechseln, kommt die Meldung „PC 2
     is being updated …“ statt eines stillen Fehlschlags; sobald PC 2 wieder
     verbunden ist, geht der Wechsel wieder.
  4. Nach dem Neustart verbindet sich PC 2 von selbst wieder (kein Handgriff,
     kein neues Koppeln); PC 1 zeigt die gleiche Version.
  5. Schlägt die Installation fehl, setzt der Updater PC 2 auf die alte
     Version zurück; PC 2 verbindet sich wieder und meldet den Grund an PC 1.
     Nach zwei Fehlversuchen mit derselben Version pausieren die
     automatischen Versuche (Meldung auf beiden PCs); ein Klick auf Install
     an PC 2 oder eine neuere Version versucht es wieder.
  6. Übertragen werden nur Programm und WebGUI (rund 2 bis 3 MB statt des
     86-MB-USB-Pakets). Ist `requirements.txt` gleich geblieben, übernimmt der
     Installer die Python-Pakete der bisherigen Version (Kopie, kein
     Download); nur wenn sie sich geändert hat, lädt PC 2 die Pakete wie
     bisher aus PyPI (Internet nötig).
  7. PCs mit verschiedenen Versionen verbinden sich weiter. Sprechen sie eine
     andere Verbindungs-Protokollversion, bleiben Handshake und Update
     möglich, nur das Weiterleiten von Maus und Tastatur wartet, bis beide
     gleich sind.
- Umstieg eines älteren FlowShift (vor `0.7.0-dev.29`) auf den Kanal: einmal den
  aktuellen Stand aus Forgejo als ZIP laden, entpacken, `install_flowshift.bat`
  doppelklicken; danach in der WebGUI Kanal „Development“ wählen und den
  Zugang eintragen. Ab dann kommen neue Stände von selbst.

Die Seite zeigt installierte Version, Kanal, Quelle, letzte Prüfung und letzte
erfolgreiche Prüfung. Installergröße und SHA-256 werden vor dem externen
Installations-Handoff geprüft. Automatische Installation wartet, bis Forwarding,
Input, Overlay und Clipboard-Transfers idle sind; bei fehlgeschlagener
Installation oder Health-Prüfung wird das vorherige Programmverzeichnis
zurückgerollt. In einem Development Checkout bleiben Prüfung und Download
verfügbar, Installation ist dort absichtlich gesperrt.

> **Wichtig:** Input-Forwarding braucht die interaktive User-Session. Ein
> Windows-**Dienst** (Session 0) kann Maus/Tastatur **nicht** capturen/injizieren.
> Deshalb wird standardmäßig **kein Dienst** installiert; NSSM ist nur optional
> (`-WithNssm`) und ausdrücklich nicht der Input-Pfad. Die GUI warnt rot, falls
> die Runtime je in Session 0 läuft. Deinstallation: `uninstall_flowshift.bat`
> (entfernt Programm und WebGUI; Einstellungen und Daten bleiben, außer mit
> `-PurgeData`).

Manuell/Dev: `src/python/` kopieren, `python tray.py --tray` starten; Einstellungen in der WebGUI.

## Plattformen

- **Produktiv heute:** Windows↔Windows (Python-Pfad).
- **Zielarchitektur:** plattformübergreifend – Linux↔Linux, Windows↔Linux,
  Linux↔Windows. Dafür ist bereits **vorbereitet** (aber noch nicht produktiv):
  ein plattformneutrales Protokoll mit Capability-Handshake
  (`platform_capabilities.py`), eine Input-Backend-Abstraktion
  (`input_backends/`) und ein Win-VK ↔ canonical ↔ Linux-evdev Key-Mapping
  (`keymap.py`, `input_events.py`).
- **Linux-Input** soll über **evdev/uinput** laufen (nicht primär X11/Wayland).
  Das Linux-Backend ist derzeit ein ehrlicher **Stub** und braucht später
  Geräte-Berechtigungen. Es gilt erst als funktionierend, wenn evdev/uinput
  wirklich implementiert und manuell getestet sind. Plan:
  [docs/linux_backend_plan.md](docs/linux_backend_plan.md).

## Konzept / Zielbild (noch NICHT implementiert)

Langfristig soll FlowShift eine komplette Monitor-Matrix per Profil umschalten
(welcher Monitor zeigt welches Gerät, Extended/Duplicated, Video-Stream). Das
ist das Zielbild, nicht der aktuelle Funktionsstand:

```
Hotkey "Tablet Focus"
┌─────────┬─────────────┬──────────────┐
│ Monitor │ Zeigt Gerät │ Modus        │
├─────────┼─────────────┼──────────────┤
│ PC-Mon1 │ Tablet (VM1)│ Extended     │
│ Tablet  │ Tablet      │ Normal       │
├─────────┴─────────────┴──────────────┤
│ Input geht an: Tablet                │
└──────────────────────────────────────┘
```

## Architektur

| Komponente | Technologie | Status |
|---|---|---|
| `src/python/tray.py` | Python (Windows API via ctypes) | **produktiv** – Runtime + Tray |
| `src/python/autostart.py` | Python | **produktiv** – Auto-start with Windows (Aufgabe `FlowShift`, sonst HKCU `Run`) für Tray und WebGUI |
| `src/python/event_log.py` | Python (plattformunabhängig) | **produktiv** – Event Log mit Stufe, Art und Gerät für die WebGUI |
| `src/python/runtime_model.py` | Python (rein, plattformunabhängig) | **produktiv** – geteilte Logik |
| `src/python/overlay_controller.py` | Python | **produktiv** – isolierter Overlay-Lifecycle + Routing |
| `src/python/overlay_host.py` | pywebview/WebView2 | **produktiv** – lokaler React-Overlay-Host |
| `src/python/overlay_native_wheel.py` | ctypes, GDI+, `UpdateLayeredWindow` | **produktiv** – Command Wheel als nativ gezeichnetes, echt durchsichtiges Fenster (ab dev.36; WebView2-Wheel nur als Rückfall) |
| `src/python/remote_preview.py` | Python (plattformunabhängig) | **produktiv** – Einstellungen, Steuernachrichten, Lebenszyklus und Kopplungsregel der Remote-Vorschau, Gründe in Klartext |
| `src/python/preview_capture.py` | Pillow | **produktiv** – Aufnahme des Monitors mit der Maus (oder Ausschnitt), Mauspfeil nur für ältere Gegenstellen, aufgenommener Bereich, JPEG nur bei Änderung, Selbsttest |
| `src/python/screen_grab.py` | ctypes, GDI `BitBlt`/`StretchBlt` | **produktiv** – schnelle Aufnahme nur des gewählten Bereichs, gleich in Zielgröße; Pillow `ImageGrab` nur als Rückfall |
| `src/python/preview_stream.py` | Python (plattformunabhängig) | **produktiv** – Bildübertragung in 16-KiB-Teilen über die Peer-Verbindung, Flusskontrolle (2 Bilder unbestätigt), Bild verwerfen statt stauen, erreichte Bildrate, Zusammensetzen, Mausposition getrennt von den Bildern (`preview_cursor`), Loopback-Test |
| `src/python/edge_handover.py` | Python (plattformunabhängig) | **produktiv** – Kantenübergabe: wer steuert wen, `edge_home`, Wachhund, Anordnungsabgleich und „Mirror arrangement“, Herkunft der Hook-Ereignisse |
| `src/python/link_sender.py` | Python (plattformunabhängig) | **produktiv** – ein Schreib-Thread je Peer-Socket: Eingaben vor Antworten vor Clipboard vor Vorschau-Bildern, nur ganze Rahmen, Verbindung bei Schreibfehler sofort neu |
| `src/python/preview_window.py` | ctypes, `UpdateLayeredWindow` | **produktiv** – Vorschaufenster auf dem steuernden PC: immer oben, nimmt nie den Fokus, Klicks gehen durch, Mauspfeil des anderen PCs sofort über dem Bild |
| `src/python/action_handlers.py` | Python (plattformunabhängig) | **produktiv** – Handler-Tabelle mit Risikoklasse und zentrale Prüfstelle der Command-Wheel-Aktionen (Kanal `wheel_swipe`/`web_api`, nur vom Tray gesetzt) |
| `webgui/` | React/Vite | **produktiv** – Einstellungen, Clipboard-Verwaltung sowie funktionale Clipboard-/Command-Wheel-Overlays |
| `flowshift-shared` | Rust (lib) | experimentell – gemeinsame Typen |
| `flowshift-service` | Rust (daemon) | **experimentell, baut derzeit nicht** |
| `flowshift-viewer` | Rust (renderer) | **Stub** – nur Platzhalter, kein Video |
| Tauri-GUI | – | **nicht vorhanden** (React läuft über Browser/WebView2) |

> Hinweis: Es gibt aktuell **keinen** funktionierenden Video-/Fullscreen-Empfänger
> und **keine** Tauri-GUI im Repo. Die vorhandene React/Vite-Oberfläche läuft
> lokal im Browser beziehungsweise im WebView2-Overlay. `flowshift-viewer` ist ein Stub;
> `flowshift-service` ist experimenteller Code, der derzeit nicht kompiliert und
> daher aus dem Cargo-Workspace ausgeschlossen ist. Siehe
> [FLOWSHIFT_AUDIT_AND_FIX_REPORT.md](FLOWSHIFT_AUDIT_AND_FIX_REPORT.md).

Siehe [docs/architecture.md](docs/architecture.md) und [docs/protocol.md](docs/protocol.md).

## Entwicklung und Veröffentlichung

- Entwickelt wird in Forgejo, Repo `private-platform/flowshift`, Zweig
  `main`. Dort liegen der aktuelle Stand, die Prüfläufe und die Merges.
- GitHub (`CryseXIII/flowshift`) bekommt nur ab und zu eine freigegebene neue
  Version; dort wird nicht entwickelt. Der Kanal „Stable“ liest GitHub
  `releases/latest`, eine stabile Version kommt also erst nach einer
  freigegebenen Veröffentlichung an. Der Kanal „Development“ bekommt jeden
  gemergten Stand aus Forgejo `main` direkt als Quellarchiv; es wird nichts
  gebaut oder hochgeladen (kein Runner, kein Inno Setup).
- Veröffentlichen (Forgejo-Stand → GitHub-Release) ist **ein** Schritt und
  läuft nur mit Viktors ausdrücklicher Freigabe für genau diese Version:
  `python3 scripts/publish_github_release.py plan` zeigt ohne etwas zu ändern,
  welcher Stand als welche Version rausginge, was seit der letzten
  GitHub-Version neu ist und was dagegen spricht.
  `publish --version X.Y.Z --freigabe "<wer, wann, wo>"` setzt `VERSION` auf
  `X.Y.Z`, legt Commit und Tag `vX.Y.Z` an, schiebt beides nach Forgejo (Zweig
  `release/vX.Y.Z`) und dann nach GitHub (`master`, nur vorspulen, nie
  erzwingen). Gebaut wird **ohne GitHub Actions** auf dem eigenen Server:
  `assets --version X.Y.Z --freigabe "..."` (über
  `/srv/opencode/autopilot/bin/flowshift-github release`, das den Token
  liefert) baut aus dem Tag `FlowShift-Setup.exe` (Inno Setup unter Wine),
  WebGUI, `update-manifest.json` und `SHA256SUMS.txt`, prüft sie wie der
  Updater, lädt sie in einen Entwurf, liest sie zurück und veröffentlicht erst
  dann. Ein roter `npm test` stoppt den Bau; nur die ausdrückliche Option
  `--rote-webgui-tests-nur-protokollieren` (nie Standard, nur auf Viktors
  Entscheidung, wie für `v0.7.0` am 25.11.) schreibt die Zahl der roten
  WebGUI-Tests ins Bau-Protokoll und baut weiter; alle anderen Prüfungen
  bleiben streng. `verify --version X.Y.Z` prüft `releases/latest` genau so, wie es ein
  installiertes FlowShift tut. Ablauf
  und Checkliste: [docs/setup.md](docs/setup.md) „Publishing a new version for
  all PCs“.
- Jede Änderung an dem, was installiert wird (Dateien, Abhängigkeiten,
  Autostart, Registry, Ports, WebGUI, Daten unter `%ProgramData%\FlowShift`),
  zieht Installer, Updater und Uninstaller im selben Schritt nach; die Doku
  wird immer mitgepflegt. Die Regeln dazu stehen in [AGENTS.md](AGENTS.md).

## Lizenz

MIT

