# FunkGateway UI 0.6.133

## Release 0.6.133

### Fehlerbehebung bei der verschlüsselten Datensicherung

- Fehlende optionale Zello-Zugangsdaten führen nicht mehr zum Abbruch der gesamten Datensicherung.
- Auch ohne eingerichteten Zello-Benutzer kann die Schlüsselbundoption ausgewählt werden.
- Ein leerer Schlüsselbund wird korrekt behandelt.
- Der Ergebnisdialog informiert ausdrücklich über nicht vorhandene Zello-Zugangsdaten.
- Vorhandene Zugangsdaten bleiben durch die bisherigen Sicherheitsprüfungen geschützt.
- Beschädigte Zugangsdaten, falsche Benutzerzuordnungen und nicht lesbare Schlüsselbunde werden weiterhin abgelehnt.
- Verschlüsselung und Wiederherstellungsschutz bleiben unverändert.

### Qualitätssicherung

- Fünf zusätzliche automatisierte Regressionstests.
- 91 gezielte Integrationstests erfolgreich bestanden.
- Gesamtregression: 1293 von 1293 Tests erfolgreich.
- Praktischer Schlüsselbundtest erfolgreich.
- Vollständige verschlüsselte Datensicherung mit aktivierter Zello-Option und leerem Schlüsselbund erfolgreich getestet.

### Installation

- Alle sieben Linux-Installationsvarianten bleiben erhalten.
- Bestehende Konfigurationen und eigene WAV-Dateien bleiben erhalten.

---

# FunkGateway UI 0.6.132

## Release 0.6.132

### Audio und Sprachuebertragung

- Konfigurierbare Audio- und Latenzeinstellungen.
- Verbesserte native Audiowiedergabe.
- Verbesserte Erkennung aktiver VoIP-Sprecher.
- Plattformunabhaengiger VoIP-Rogerbeep.
- Verbesserte PTT-Sitzungssteuerung.

### Datensicherung und Wiederherstellung

- Vollstaendige passwortgeschuetzte Datensicherung.
- AES-256-GCM-Verschluesselung mit Scrypt-Schluesselableitung.
- Sicherung von Programmeinstellungen und Profilen.
- Sicherung von nativen Mumble-Einstellungen und Zertifikaten.
- Sicherung referenzierter individueller Audio- und Bilddateien.
- Optionaler Export und Import von Zello-Zugangsdaten.
- Vorschau vor der Wiederherstellung.
- Automatische lokale Rueckfallsicherung.
- Transaktionale Wiederherstellung mit Wiederanlaufschutz.
- Kontrollierte Betriebsfreigabe nach einer Wiederherstellung.
- Optionales Aufraeumen abgeschlossener Rueckfallsicherungen.
- Gemeinsame Erinnerung an den letzten Sicherungsordner.
- Bisheriger JSON-Export und -Import bleiben erhalten.

### FRN

- Verbesserter oeffentlicher Raumchat.
- Unterstuetzung privater Nachrichten.
- Vermeidung doppelter eigener Chatnachrichten.
- Einheitliche Teilnehmergrafiken fuer Desktop und Android.
- Crosslink: gekreuzte Pfeile.
- Gateway: Handfunkgeraet mit Display.
- PC-User: Headset mit Mikrofon.
- Gruen fuer freie Teilnehmer, Rot fuer RX und Orange fuer eigenes TX.

### Installation und Qualitaetssicherung

- Installer und venv-Reparatur um keyring ergaenzt.
- Versionsangaben vereinheitlicht.
- 1288 automatisierte Funktionstests erfolgreich abgeschlossen.
- Datensicherung und Wiederherstellung praktisch getestet.
- FRN-Teilnehmergrafiken praktisch geprueft.

---

# FunkGateway UI 0.6.130

## Release 0.6.130

- Mumble: Speicherzugriffsfehler beim Verbindungsaufbau mit Server-Mute oder Server-Deaf behoben.
- Rekursive Teilnehmeraktualisierung durch wiederholte PC-PTT-Abschaltung verhindert.
- Teilnehmeränderungen bei PC-PTT nur noch melden, wenn sich der PTT- oder TX-Zustand tatsächlich verändert.
- Unabhängige Gateway-RX-PTT bleibt bei deaktivierter PC-PTT erhalten.
- Drei automatisierte Regressionstests für Mumble-PTT ergänzt.
- Verbindungstest mit Mumble-Server 1.5.517 bei aktivem Server-Mute erfolgreich.
- Versionsangaben in constants.py und __init__.py auf 0.6.130 aktualisiert.

# FunkGateway UI 0.6.21

## Release 0.6.21

- Linux-Abschlussfehler behoben: Das Hauptfenster wird beim Beenden sofort ausgeblendet, bevor Backend-Aufräumarbeiten laufen.
- Alle Qt-Timer werden beim Shutdown gestoppt, damit während des Beendens keine neuen Polls oder Routing-Arbeiten starten.
- Abschaltschritte für FRN, PC-Mikrofonmonitor, Papagei, Gateway/Audio/PTT, TeamSpeak, Mumble und globalen FRN-Hotkey werden einzeln zeitlich protokolliert.
- Mumble-SSH/Ice-Tunnel wird beim Programmende nicht mehr synchron bis zu zwei Sekunden abgewartet; SIGTERM genügt beim Exit.
- Verhindert den GNOME-Dialog „FunkGateway UI antwortet nicht“ durch aufsummierte synchrone Wartezeiten im sichtbaren Qt-Fenster.
- Keine Änderung an FRN-Hotkey-, Hold-PTT- oder Installer-Logik aus 0.6.20.

# FunkGateway UI 0.6.20

## Release 0.6.20

- Installer für Debian/Ubuntu und Generic Linux auf konsistente pynput-Installation vereinheitlicht.
- Release-Pakete installieren pynput jetzt ebenfalls direkt in der virtuellen Umgebung.
- Generic Installer berücksichtigt apt, dnf, pacman und zypper mit distributionsspezifischen X11/XTest-, Audio- und GSM-Abhängigkeiten.
- Bei dnf/pacman/zypper verhindert ein einzelnes nicht verfügbares Paket nicht mehr die Installation aller übrigen Pakete.
- Vor dem Start werden Python-venv und die zentralen Python-Abhängigkeiten ausdrücklich geprüft.
- Versionsmetadaten in constants.py, __init__.py und main.py auf 0.6.20 synchronisiert.
- Funktionierende FRN-Hotkey- und Hold-PTT-Logik aus 0.6.19 bleibt unverändert.

# FunkGateway UI 0.6.19

## Release 0.6.19

- Vorhandene venvs werden beim Start auf fehlendes pynput geprüft.
- Fehlendes pynput wird für den systemweiten FRN-Hotkey automatisch nachinstalliert.
- Ein fehlgeschlagenes Nachinstallieren blockiert FunkGateway nicht; lokaler Hotkey bleibt verfügbar.
- repair-venv.sh installiert und prüft pynput jetzt ebenfalls.
- Systemweiter X11-Hotkey kann dadurch nach Updates zuverlässig Press/Release für echtes Hold-PTT liefern.

## Release 0.6.18

- Lokale FRN-Hotkeys verwenden echte Press-/Release-Ereignisse statt QShortcut-Toggle.
- F9 und andere normale Tasten respektieren „Halten zum Senden“ jetzt korrekt.
- Globaler Hotkey zeigt seinen Backend-Status direkt im FRN-Audio/PTT-Bereich.
- Fehler beim Start des systemweiten Listeners werden sichtbar statt lautlos ignoriert.
- Bei nicht verfügbarem globalen Backend fällt der Hotkey sicher auf lokal zurück.
- Wayland wird als Einschränkung erkannt; aktueller globaler Listener benötigt X11.

## Release 0.6.17

- FRN-PTT-Hotkey kann wahlweise nur in FunkGateway oder systemweit arbeiten.
- Sicherer Standard ist „Nur in FunkGateway“.
- Systemweiter Hotkey funktioniert auch bei aktivem Mumble-/Browser-/anderen Fenster.
- Systemweiter Hotkey ist nur bei verbundener FRN-Sitzung im PC-User-Modus wirksam.
- Hinweis auf mögliche Tastenkonflikte mit anderen Programmen ergänzt.
- pynput als optionale technische Grundlage für systemweite Hotkeys ergänzt.

## Release 0.6.16

- Modifier-Hotkeys für FRN PTT reagieren schneller.
- Abfrageintervall für STRG, ALT, ALT GR, SHIFT und Windows/Super von 40 ms auf 10 ms reduziert.
- Präziser Qt-Timer für unmittelbarere Hold-PTT-Reaktion.

## Release 0.6.15

- Letzter FRN-Raum bleibt nach einem normalen Trennen im Feld „Raum“ erhalten.
- Schnelles Wiederverbinden ohne erneute Raumauswahl möglich.
- Sitzungsabhängige Daten wie Teilnehmer, Sprecherstatus und Pegel werden weiterhin zurückgesetzt.

## Release 0.6.14

- ALT GR wird bei der FRN-Hotkey-Aufnahme als eigene Taste erkannt.
- Anzeige ist jetzt sauber „ALT GR“ statt einer kryptischen Tastenkombination.
- Hold-Modus unterstützt ALT GR: drücken = TX, loslassen = RX.
- Latch-Modus unterstützt ALT GR als Umschalttaste.

## Release 0.6.13

- FRN-Hotkey wird per Tastendruck aufgenommen; kein manuelles Eingeben von „Ctrl“, „Alt“ oder „Meta“ mehr nötig.
- STRG, ALT, SHIFT und Windows/Super allein werden verständlich angezeigt und übernommen.
- Mumble-Adminpanel zeigt den aktuell gesetzten Gateway-Benutzer direkt an.
- Markierter Mumble-Benutzer kann per Button als Gateway gesetzt werden.
- Gateway-Benutzer wird in der verbundenen Benutzerliste mit ★ hervorgehoben.

## Release 0.6.12

- STRG, ALT, SHIFT und Windows/Super einzeln als FRN-PTT-Hotkey auswählbar.
- Hold-Modus: Tastendruck schaltet TX ein, Loslassen sicher wieder auf RX.
- Latch-Modus: erster Tastendruck TX an, nächster Tastendruck TX aus.
- Normale Hotkeys wie F9 oder Ctrl+F9 bleiben verfügbar.
- Automatische maximale Sendedauer bleibt auch bei Hotkey-PTT aktiv.

## Release 0.6.11

- Einzelne Modifikatortasten für FRN-PTT vorbereitet; Hold-Verhalten in 0.6.12 vervollständigt.

## Release 0.6.10

- Mumble-Adminpanel in Status, Benutzer & Räume, Ice / SSH und Schutz & Bridge gegliedert.
- Benutzer und Räume direkt nebeneinander, gemeinsamer Refresh und direkter Benutzer→Raum-Workflow.
- Frei wählbarer FRN-PTT-Hotkey, Standard F9, leer = deaktiviert.
- Hotkey nur im PC-User-Modus; maximale Sendedauer bleibt wirksam.

## Release 0.6.9

- Aktuell verbundene Mumble-Benutzer können im direkten Ice-/SSH-Adminmodus geladen werden.
- Anzeige von Benutzername, aktuellem Channel, CID und Live-Session-ID.
- Ausgewählte Benutzer können mit dem Ice Write-Secret in den gewählten Ziel-Channel verschoben werden.
- Benutzerliste wird nach erfolgreichem Verschieben automatisch aktualisiert.
- Bridge-Modus bleibt absichtlich auf freigegebene Gateway-Funktionen beschränkt.

## Release 0.6.8

- Mumble-Verbindungsstatus ist nicht mehr von allen optionalen D-Bus-Abfragen abhängig.
- getCurrentUrl/Verbindung wird als primärer Zustand behandelt.
- Fehler bei Sprecherliste, Mute/Deaf oder Transmit-Mode lassen eine echte Mumble-Verbindung bestehen.
- Dauerzustand „Mumble prüft …“ bei D-Bus-Fehlern behoben.
- Neuer Zustand „Mumble Status unklar“ bei nicht lesbarer lokaler Verbindungssteuerung.
- Teilweise fehlende Zusatzinformationen werden im Mumble-Reiter als Diagnose angezeigt.

## Release 0.6.7

- Hauptpasswort-Fallback für FRN-Serverlogins ist standardmäßig deaktiviert.
- Neuer optionaler Schalter „Hauptpasswort-Fallback erlauben“; Einstellung wird gespeichert.
- Ohne dynamisches Passwort wird die Serveranmeldung standardmäßig vor dem Sprachserver-Login beendet.
- Bewusst aktivierter Fallback wird im Diagnose-Log ausdrücklich gekennzeichnet.
- SystemManager-Explorer merkt sich die Herkunft einer tatsächlich gestarteten Abfrage (manuell/automatisch).
- Eine übersprungene Zusatzabfrage kann die Klassifikation einer bereits laufenden Abfrage nicht mehr überschreiben.
- Fehler manueller SystemManager-Abfragen lösen keinen automatischen Backoff und keine Schutzpause aus.

## Release 0.6.6

- Diagnosemeldungen unterscheiden jetzt klar zwischen SystemManager, FRN-Sprachserver und Protokollfehlern.
- `SYSTEMMANAGER:` kennzeichnet Fehler bei Serverlisten und dynamischem Passwort.
- `FRN-SERVER:` kennzeichnet Verbindungs- und Loginfehler zum eigentlichen FRN-Server.
- `FRN-SERVER BLOCK:` kennzeichnet echte `<AL>BLOCK</AL>`-Ablehnungen.
- `FRN-PROTOKOLL:` kennzeichnet unerwartete/abweichende Protokollantworten.
- Unklassifizierte Fehler aus dem FRN-Verbindungsclient werden als `FRN-SERVER:` gekennzeichnet.

## Release 0.6.5

- FRN Login-1-Kompatibilität verbessert: führende NUL-/C0-Steuerbytes werden vor der Protokollprüfung entfernt.
- Rohantwort bleibt unverändert im Diagnose-Log sichtbar.
- Antworten wie `\\x002014003` werden als `2014003` korrekt akzeptiert.
- Echte `<AL>BLOCK</AL>`-Antworten bleiben weiterhin echte Server-Ablehnungen.
- Veralteten Hinweis auf „Alpha 9“ in der BLOCK-Fehlermeldung entfernt.

## Release 0.6.4

- Einstellbare SystemManager-Schutzpause für automatische FRN-Listenabfragen.
- Schutzpause kann aktiv/deaktiviert werden; Dauer 1–120 Minuten, Standard 15 Minuten.
- Nach 3 aufeinanderfolgenden automatischen SystemManager-Fehlern wird die Automatik pausiert.
- Manuelles „Serverliste laden“ umgeht die Schutzpause jederzeit bewusst und bleibt verfügbar.
- Manuelle Fehler zählen nicht zum automatischen Schutzschwellenwert.
- Erfolgreiche Abfragen setzen Fehlerzähler, Backoff und Schutzpause zurück.
- UI zeigt „Automatik: bereit“, „Schutzpause: aus“ oder die ungefähre Restdauer der Pause.
- Einstellungen werden in der FunkGateway-Konfiguration gespeichert.

## Release 0.6.3

- FRN-SystemManager-Hintergrundabfragen von 20 Sekunden auf ca. 3 Minuten reduziert.
- Automatische Aktualisierung fragt nur noch den zum ausgewählten/verbundenen Server passenden SystemManager ab; `Alle` löst im Hintergrund keine Abfrage aller drei Systeme mehr aus.
- Aktiver Raum bleibt ohne SystemManager-Polling sofort über die echte FRN-Teilnehmerliste aktuell.
- Bei Reset, Verbindungsabbruch oder `connection refused` greift ein Backoff von 1, 2, 5 und 10 Minuten.
- Nach einer erfolgreichen SystemManager-Abfrage wird das normale 3-Minuten-Intervall wiederhergestellt.
- Manuelles Laden der Serverliste bleibt unverändert verfügbar.

## Release 0.6.2

- Funk → FRN korrigiert: Funk-RX/VOX steuert FRN-TX in Funk-Gateway und Funk-Papagei automatisch.
- FRN-TX liest in Funkmodi direkt aus `funkgateway_rx_source` / `FunkGateway_RX_Input`; PC-User behält den gewählten Mikrofoneingang.
- Nach Funkende wird FRN zuverlässig mit `RX0` auf Empfang zurückgeschaltet.
- Endet der Funkträger noch während `TX_WAITING`, wird die Anforderung sauber abgebrochen; verspätete TX-Freigaben können FRN nicht mehr in TX festhalten.
- Funk-Papagei wird für FRN jetzt als automatischer Funkmodus behandelt; keine manuelle/latchende FRN-PTT.
- Gateway-Stop und NOT-AUS lösen einen eventuell aktiven FRN-TX-Zustand zusätzlich sicher.
- FRN → Funk bleibt über den bestehenden FunkGateway-TX/VOX-Pfad unverändert erhalten.

## Release 0.6.1

- Native FRN-Unterstützung als Alpha direkt in FunkGateway UI.
- FRN-Login-Kompatibilität für unterschiedliche Servervarianten verbessert; Standard-VX ist `20261016`.
- Server-/Raumlisten, direkte `NET_NAMES`-Raumliste, Teilnehmerstatus, FRN-Audio und Raumwechsel integriert.
- Teilnehmerstatus: grün = idle, rot = anderer Sprecher, orange = FunkGateway sendet selbst.
- Aktiver Raum wird sofort aus der Teilnehmerliste gezählt; andere Raumbelegungen werden etwa alle 20 Sekunden über den SystemManager aktualisiert.
- PC-User erhält globale FRN-PTT; im Funk-Gateway-Modus folgt FRN-TX automatisch dem Gateway.
- Debian/apt-Installation ergänzt `libgsm1`.
- Der eingebaute Updater erkennt `v0.6.1` als neuere Version gegenüber 0.6.0.

## V6 FRN Native Alpha 9

- Native FRN-Unterstützung direkt in FunkGateway UI unter **Integrationen → FRN · Alpha** integriert; TeamSpeak und Mumble bleiben parallel verfügbar.
- FRN-SystemManager für DE Alternativ, DE Original und Russland, Serversuche, Server-/Raumtrennung, manuelle Raumeingabe und direkte `NET_NAMES`-Raumliste.
- Raumwechsel bereinigt: interner Disconnect behält den Zielraum; ein echtes Trennen setzt nur Sitzungsdaten zurück.
- Bereits aktive Räume werden bei Auswahl-/Refresh-Ereignissen still erkannt; keine doppelten `Dieser Raum ist bereits verbunden`-Meldungen mehr.
- FRN-Kompatibilität erweitert: Default-VX `20261016`; Login-Stufe 1 akzeptiert klassische Antworten sowie ein exaktes Echo der konfigurierten VX-Kennung. Erfolgreich mit unterschiedlichen EuroGate-/Bayernfunk-Servervarianten getestet.
- Client-Klasse automatisch nach FunkGateway-Modus: PC-User `CL=2`, Funk-Gateway `CL=1`; manuelle Auswahl bleibt für legitime FRN-Kompatibilität möglich.
- Teilnehmerliste mit Funkstatus: **grün = idle**, **rot = anderer Sprecher**, **orange = FunkGateway selbst sendet**.
- Die Belegung des aktiven Raums wird sofort aus der aktuellen Teilnehmerliste übernommen. Die anderen Raumbelegungen werden alle **20 Sekunden** schonend vom SystemManager aktualisiert; Auswahl und laufende Sitzung bleiben erhalten.
- Getrennte FRN-RX-/TX-Pegel und GSM 06.10 WAV49 Audio über `libgsm`.
- Globale FRN-PTT im PC-User-Modus mit Halten oder Verriegelung und optionaler TX-Zeitbegrenzung. Im Funk-Gateway-Modus keine manuelle PTT; TX folgt dem Gatewaybetrieb.
- Debian-Installation ergänzt `libgsm1`.

## Release 0.6.0

- Neues 0.6-Design mit System-/Hell-/Dunkelmodus, sechs Farbschemata, modusabhängigen Icons, Live-Statuskarten und analogem S-Meter.
- Vier klar getrennte Betriebsarten: PC-User, Funk-Gateway, Funk-Papagei und VoIP-Papagei.
- Unterstützte VoIP-Programme sollen Ein- und Ausgabe auf **Standard/Default** lassen. FunkGateway routet TeamSpeak, Mumble, TeamTalk, Zello und weitere erkannte Sprachstreams automatisch passend zur Betriebsart.
- PC-User verwendet die aktuellen System-Defaults; Funk-Gateway routet auf `funkgateway_tx` / `funkgateway_rx_source`; VoIP-Papagei auf seine getrennten RX-/TX-Pfade.
- Funk-Papagei mit Vorlaufpuffer, Rückgabeverzögerung, PTT-Vorlauf, Maximaldauer, optionalem Rogerbeep und Papageibake.
- VoIP-Papagei mit getrenntem RX-/TX-Routing, Aufnahme/Rückgabe, Rückkopplungssperre und automatischem Routing-Wächter.
- Allgemeiner HF-Exklusivschutz: Papagei, Rufzeichenbake, Papageibake, DTMF-Vollzugsmeldungen und interne Ansagen sperren VoIP→Funk bis zum vollständigen Ende der Aussendung.
- DTMF `*91#` aktiviert den Funk-Papagei mit hörbarer Vollzugsmeldung; `*90#` wechselt zuverlässig zurück in den Funk-Gateway-Betrieb und initialisiert den VoIP→Funk-Audioweg nach der Bestätigung einmalig neu.
- Erwartete Pipe-Abbrüche bei kontrollierten Audio-Neustarts werden nicht mehr als echte RX-Fehler geloggt.
- Hardware-Port-Watchdog für Mic/Line-In sowie getrennte PC-Portwahl und Wiederherstellung.
- Shell-Skripte werden in Release-ZIPs mit ausführbaren Unix-Rechten (755) ausgeliefert.

## Entwicklungsverlauf 0.6.0

### 0.6.0 Test 21
- DTMF-Vollzugsmeldungen starten den Selbstrücklaufschutz weiterhin unverändert, werden im Log aber jetzt korrekt als `dtmf_ack` statt fälschlich als `parrot` bezeichnet.
- Erwarteter `Broken pipe` beim kontrollierten Gateway-Reinit nach Funk-Papagei → Funk-Gateway wird als normaler Prozesswechsel unterdrückt und nicht mehr als RX-Fehler geloggt.

### 0.6.0 Test 20
- DTMF `*90#`: Betriebsart wird jetzt vor dem Papagei-Haken umgeschaltet. Dadurch erkennt derselbe zentrale Moduswechsel wie bei der UI den Live-Wechsel Funk-Papagei → Funk-Gateway und baut die Audio-Bridge vollständig neu auf; stummer PTT-Träger trotz korrekt geroutetem `funkgateway_tx` wird behoben.
- Defensiver Fallback hebt Papagei-/HF-Mutes auf und stößt den Gateway-Reinit an, falls die UI bereits Funk-Gateway anzeigt.
- Hilfe, Einrichtungsassistent und RX-Hinweise angepasst: VoIP-Programme sollen Ein- und Ausgabe auf **Standard/Default** lassen; FunkGateway routet TeamSpeak/Mumble/TeamTalk/Zello und weitere unterstützte Clients automatisch je Betriebsart.
- Dokumentation zum Audio-Routing entsprechend aktualisiert.


### 0.6.0 Test 19
- DTMF `*90#`: Nach der Vollzugsmeldung „VoIP-Betrieb“ wird der Funk-Gateway-Audioweg nochmals sauber neu initialisiert. Dadurch bleibt VoIP→Funk nach einem DTMF-gesteuerten Wechsel aus dem Funk-Papagei nicht mehr stumm, während PTT weiterhin anspricht.
- HF-Schutz bleibt bis zum vollständigen Ende der Vollzugsmeldung aktiv; der Gateway-Reinit erfolgt erst danach.
### 0.6.0 Test 18

- Funk-Papagei → Funk-Gateway baut den laufenden RF-Audioweg automatisch neu auf; kein manuelles Stop/Start mehr bei stummer PTT.
- `*90#` wartet mit dem Betriebsartwechsel bis laufende Papagei-/Bake-/Schutzaussendungen vollständig beendet sind.
- `*91#` markiert den DTMF-Steuerträger vor dem RX-Neuarmieren; die Vollzugsmeldung kann nach echtem Funkende zuverlässig senden.
- Erwarteter `Broken pipe` beim kontrollierten RX-Neuarmieren wird nicht mehr als echter RX-Fehler behandelt.
- HF-Schutz bleibt erhalten: Papagei, Baken und DTMF-Vollzugsmeldungen sperren VoIP→Funk bis zum vollständigen Aussendungsende.
- DTMF-Modusbestätigungen bleiben bei der internen Gateway-Neuinitialisierung erhalten.

### 0.6.0 Test 17
- Funk-Papagei wird beim Betriebsartwechsel jetzt sofort vollständig initialisiert, obwohl der synchronisierte Papagei-Haken mit blockierten Qt-Signalen gesetzt wird.
- Ein bereits laufender RX-Detektor wird beim Wechsel Funk-Gateway → Funk-Papagei neu bewaffnet, damit ein alter Aktivzustand die erste Papagei-RX-Flanke nicht verschluckt.
- `start_gateway()` routet VoIP nicht mehr hart als `gateway`, sondern immer nach der tatsächlich aktiven Betriebsart.
- Funk-Papagei hält VoIP-Clients auf Desktop-Default und schaltet deren Wiedergabestreams zusätzlich hart stumm; TeamSpeak/Mumble/TeamTalk/Zello usw. können dadurch nicht in Papagei-, Rufzeichenbake-, DTMF-ACK- oder andere geschützte HF-Aussendungen hineinmischen.
- Bestehender RF-Exclusive/Bake-Schutz bleibt aktiv; interne Papagei-/Bake-/ACK-WAVs umgehen den gemischten FunkGateway-TX-Monitor und gehen direkt zum gewählten Funkgeräte-Ausgang.
- Shell-Skripte bleiben mit 755-Rechten verpackt.

### 0.6.0 Test 16
- Modus-Routing ist jetzt die einzige Autorität: alte Papagei-Stream-IDs werden beim Stoppen nicht mehr restauriert.
- PC-User routet unterstützte VoIP-Clients auf die jeweils aktuellen System-Defaults; Funk-Gateway auf FunkGateway_TX/RX_Input; VoIP-Papagei auf seine isolierten RX/TX-Geräte.
- Zusätzliche Routing-Nachprüfungen nach dem Verlassen des VoIP-Papageis fangen neu erzeugte TeamSpeak/Mumble/TeamTalk/Zello-Streams ab.
- VoIP-Programme können im Regelfall dauerhaft auf Standard/Default Input und Output bleiben.
- Verpackung korrigiert: Shell-Skripte werden mit ausführbaren Unix-Rechten (755) ausgeliefert.
- TeamSpeak-Hinweis präzisiert: ClientQuery kann Mute/Channel Commander steuern, aber keinen echten PTT-Tastendruck synthetisieren; deshalb wird keine scheinbare Auto-PTT-Funktion ausgeliefert.

### 0.6.0 Test 15

- Modus-Routing ist jetzt ein globaler Watchdog und nicht mehr an einen laufenden Funk-Bridge-Prozess gebunden.
- PC-User routet unterstützte VoIP-Clients dauerhaft auf das jeweils aktuelle **System-Default Input/Output** zurück; EasyEffects oder andere konkrete Geräte werden nicht fest verdrahtet.
- Funk-Gateway routet VoIP-Wiedergabe auf `funkgateway_tx` und VoIP-Aufnahme auf `funkgateway_rx_source`.
- VoIP-Papagei routet Wiedergabe auf `funkgateway_voip_parrot_rx` und Aufnahme auf `funkgateway_voip_parrot_source`.
- Neu gestartete oder nach einem Reconnect neu erzeugte TeamSpeak-/Mumble-/TeamTalk-/Zello-Streams werden nach spätestens etwa 1,5 Sekunden wieder dem aktuellen Modus entsprechend zugeordnet.
- Funk-Papagei wird nicht mehr durch den alten Gateway-Watchdog versehentlich wieder auf `funkgateway_tx` gezogen.
- Empfehlung: VoIP-Programme selbst auf **Standard/Default** für Ein- und Ausgabe lassen; FunkGateway übernimmt nur die temporäre Modus-Umschaltung.

### 0.6.0

- Test 13: plattformübergreifendes VoIP-Papagei-Routing für RX und TX. Unterstützte Pulse/PipeWire-Sprachclients (u. a. TeamSpeak, Mumble, TeamTalk, Zello; zusätzlich generische `media.role=phone`-Streams) werden im VoIP-Papagei automatisch auf die dedizierten RX-/TX-Pfade verschoben und beim Verlassen des Modus auf ihre ursprünglichen Geräte zurückgesetzt. Numerische Stream-/Geräte-IDs werden nicht fest verdrahtet.
 Test 11
- Aktiver Reiter übernimmt jetzt die Farbe der aktuellen Betriebsart (PC blau, Gateway grün, Funk-Papagei orange, VoIP-Papagei violett).
- Moduskachel-QSS weiter vereinfacht, um verbleibende QPushButton-Stylesheet-Parserwarnungen zu beseitigen.
- Betriebsart ist die maßgebliche Papagei-Einstellung; der Funk-Papagei-Haken wird beim Moduswechsel sicher synchronisiert.
- PC-Mikrofon-Livemonitor wird automatisch wiederhergestellt und bei Quellenwechsel neu gestartet; S-Meter sowie RUHE/SPRICHT-Anzeige sind live.
- Moduskachel-QPushButton-Styles auf Qt-kompatible Vollrahmen umgestellt, um Stylesheet-Parserwarnungen zu vermeiden.


### 0.6.0 Test 10
- Start-Dashboard kompakter: Betriebsart als normale Modulkachel statt Vollbreitenkarte.
- Analoges Funk-S-Meter mit Livepegel: PC-Mikrofon, Funk-RX oder VoIP-RX je nach Modus.
- Dashboard-Zustände werden weiterhin alle 500 ms live aktualisiert.
- VoIP-Papagei liefert nun ebenfalls einen Live-Eingangspegel an das Dashboard.


### 0.6.0 Testbuild 9
- Dashboard und Live-Statusleiste verwenden jetzt den echten TeamSpeak-/Mumble-Verbindungsstatus statt nur den Modul-Haken.
- Geschlossener oder nicht erreichbarer TeamSpeak-Client wird automatisch als „TeamSpeak getrennt“ angezeigt.
- VoIP-Statuskarte wechselt entsprechend aus dem Aktiv-Zustand.

## 0.6.0 Testbuild 6

### Testbuild 8 – modusabhängiges Dashboard
- Dashboard-Karten folgen jetzt der Modusfarbe: PC-User blau, Funk-Gateway grün, Funk-Papagei orange, VoIP-Papagei violett.
- PC-User zeigt Mikrofon, PC-Audio, VoIP und Audio-Port statt Funk-RX/PTT.
- Funk-Papagei zeigt Funk-RX, Aufnahme, Wiedergabe und Papageibake.
- VoIP-Papagei zeigt VoIP-RX, Aufnahme, Wiedergabe und Auto-Routing.
- Live-Statusleiste zeigt je Betriebsart nur die dafür relevanten Zustände.
- Große Modusstatuskarte übernimmt ebenfalls die jeweilige Modusfarbe.

### Dashboard-Feinschliff (Test 7)
- Startseiten-Banner nutzt die verfügbare Fensterbreite stärker und skaliert weiterhin proportional.
- Statuskarten verwenden ruhige Theme-Flächen mit farbigen Status-Akzentleisten statt Vollflächenfarben.
- Aktive Moduskachel wird mit einer farbigen Seitenleiste hervorgehoben.
- Live-Statusleiste zeigt kleine farbige Statuspunkte.
- Pulse/PipeWire-Portnamen werden auf dem Dashboard lesbarer dargestellt (z. B. Line In, Rear Mic).
- Startseitenüberschrift und Modushinweis wurden kompakter gestaltet.
- Live-Statusleiste in allen Reitern.
- Direkt anklickbare Moduskacheln auf der Startseite.
- Dashboard-Karten für RX, TX/PTT, VoIP und Audio-Port.
- Optionales allgemeines Startseiten-Banner; proportional mit der Fenstergröße skalierend.
- Bannerpfad und Sichtbarkeit werden gespeichert.
- Status-Badges und modernisierte Startseitenoptik.

- Funk-Papagei-Checkbox und Betriebsart sind nun bidirektional synchron: manuell EIN wechselt zu Funk-Papagei, manuell AUS zurück zu Funk-Gateway.
# FunkGateway UI 0.6.0

## 0.6.0 Test 5
- RX-Hardware-Port (Mic/Line-In) wird bei manueller Auswahl sofort gespeichert.
- Wiederherstellen- und Watchdog-Optionen werden sofort gespeichert.
- Der RX-Port-Watchdog bevorzugt den gespeicherten Soll-Port und stellt ihn nach Neustart wieder her.

## Design / Themes
- neues Theme-System mit **System**, **Hell** und **Dunkel**
- sechs vordefinierte Farbschemata: Funk Blau, Radio Grün, Graphit, Nachtfunk, Bernstein und Kontrast
- automatische kontrastreiche Schriftfarbe auf Akzentflächen
- farbige Modusidentität mit eigenen Icons für PC-User, Funk-Gateway, Funk-Papagei und VoIP-Papagei
- neuer Reiter **Darstellung** mit Live-Vorschau

## HF-/Bake-Schutz
- allgemeiner HF-Exklusivschutz für automatische interne Funkansagen
- Rufzeichenbake sperrt während der Wiedergabe gezielt den VoIP→HF-Weg
- Papageibake, DTMF-Vollzugsmeldungen und Schutzansagen verwenden denselben Schutzmechanismus
- TeamSpeak/Mumble bleiben lokal benutzbar; nur Streams auf FunkGateway_TX werden temporär stummgeschaltet
- neue VoIP-Streams werden während einer geschützten Ansage nachgefasst
- nach Ende und Nachlauf der Ansage wird der VoIP→HF-Weg automatisch wieder freigegeben

## 0.5.9.45

- Kritischer Modus-Fix: Funk-Papagei und Papageibake laufen ausschließlich in der Betriebsart Funk-Papagei.
- PC-User, Funk-Gateway und VoIP-Papagei starten keinen Funk-Papagei-RX-Capture mehr aufgrund alter gespeicherter Flags.
- Beim Verlassen des Funk-Papagei-Modus werden wartende/laufende Papageibaken und der RX-Capture beendet.
- Alte absolute Pfade auf mitgelieferte `default_wavs` aus früheren Versionsordnern werden automatisch auf den aktuellen Programmordner migriert.
- Fehlende Papageibaken-WAVs verursachen keinen Sekunden-Logspam mehr; neuer Versuch frühestens nach 60 Sekunden.
- DTMF `Papagei EIN` wechselt explizit in die Betriebsart Funk-Papagei, damit die harte Modustrennung die Fernsteuerung nicht bricht.

## 0.5.9.45

- Kritischer Modus-Fix: Funk-Papagei und Papageibake laufen ausschließlich in der Betriebsart Funk-Papagei.
- PC-User, Funk-Gateway und VoIP-Papagei starten keinen Funk-Papagei-RX-Capture mehr aufgrund alter gespeicherter Flags.
- Beim Verlassen des Funk-Papagei-Modus werden wartende/laufende Papageibaken und der RX-Capture beendet.
- Alte absolute Pfade auf mitgelieferte `default_wavs` aus früheren Versionsordnern werden automatisch auf den aktuellen Programmordner migriert.
- Fehlende Papageibaken-WAVs verursachen keinen Sekunden-Logspam mehr; neuer Versuch frühestens nach 60 Sekunden.
- DTMF `Papagei EIN` wechselt explizit in die Betriebsart Funk-Papagei, damit die harte Modustrennung die Fernsteuerung nicht bricht.

## 0.5.9.44

- PC-User: eigene Hardware-Port-Auswahl für Aufnahmequellen (z. B. Front-Mic, Rear-Mic, Line-In).
- PC-User: eigener Hardware-Port-Watchdog, getrennt vom Funk-RX-Watchdog.
- PC-User: gewählter Port kann beim Modusstart und nach Audio-Neusuche wiederhergestellt werden.
- Startseite passt Titel, Statusfelder und Hinweise an PC-User, Funk-Gateway, Funk-Papagei und VoIP-Papagei an.
- PTT-Status wird in Nicht-Funk-Modi nicht mehr als relevante Startseiteninformation angezeigt.

# FunkGateway UI 0.5.9.44 – Layout/Scroll-Fix

- Einstellungsseiten sind horizontal und vertikal bei Bedarf scrollbar.
- Mehr Innenabstand verhindert abgeschnittene Beschriftungen an Fensterrändern.
- Lange QFormLayout-Zeilen dürfen umbrechen; Eingabefelder wachsen flexibel.
- Standardfenster etwas vergrößert, bleibt aber auch auf kleineren Displays nutzbar.
- Der RX-Hardware-Port-Watchdog aus 0.5.9.42 ist in beiden synchronisierten Builds enthalten.

# FunkGateway UI 0.5.9.41

## Kritischer PTT-Sicherheitsfix für PC-/VoIP-Modi

- PC-User und VoIP-Papagei dürfen keine Funk-PTT mehr initialisieren oder schalten.
- `set_ptt()` ist gegen fehlende/`None`-PTT-Objekte abgesichert.
- Beim Wechsel in PC-User oder VoIP-Papagei wird ein eventuell noch vorhandenes PTT-Objekt sicher freigegeben, geschlossen und verworfen.
- Beim Stoppen des Funkbetriebs wird das PTT-Objekt ebenfalls vollständig geschlossen.
- Verhindert den Fehler `NoneType object has no attribute key` im PC-User-Modus.

# FunkGateway UI 0.5.9.40

## Optionaler RX-Hardware-Port für Shared Mic/Line-In

- Funk-RX kann jetzt optional einen konkreten Hardware-Eingangsport der gewählten Aufnahmequelle fest vorgeben.
- Gedacht für Soundkarten mit gemeinsam genutztem bzw. umschaltbarem Mic-/Line-In-Anschluss.
- Verfügbare Ports werden über PipeWire/PulseAudio (`pactl`) ermittelt und mit ihrem aktiven/verfügbaren Status angezeigt.
- Auswahl bleibt für normale USB-/Ein-Port-Geräte standardmäßig deaktiviert und ist damit rückwärtskompatibel.
- Optional kann der gewählte Port beim Programmstart, nach „Audiogeräte neu suchen“ und unmittelbar vor dem Start von Funk-RX automatisch wiederhergestellt werden.
- Ein manueller Button „Hardware-Port jetzt anwenden“ erlaubt die direkte Prüfung.
- Quelle, Port und Wiederherstellungsoption werden in `config.json` gespeichert.
- Beispiel Shared-Port: `analog-input-linein` statt `analog-input-mic`.

---

# FunkGateway UI 0.5.9.39 – vorheriger Stand

## Papagei / TeamSpeak Channel Commander

- Channel Commander wird während einer Funk- oder VoIP-Papagei-Rückgabe jetzt vom internen Wiedergabezustand gehalten.
- Kurze leise Stellen oder ein abfallender TeamSpeak-VOX-/Sprechstatus können Channel Commander während der laufenden Rückgabe nicht mehr kurz ausschalten.
- Erst nach dem tatsächlichen Ende der Papagei-Wiedergabe wird die Haltefunktion aufgehoben und Channel Commander wieder freigegeben.
- Die vorhandene VoIP-Auto-Routing-Funktion bleibt erhalten.

# FunkGateway UI 0.5.9.38 – VoIP-Papagei Auto-Routing und Channel Commander

- VoIP-Papagei: automatische Umleitung unterstützter VoIP-Wiedergabestreams auf `FunkGateway_VoIP_Parrot_RX` bleibt standardmäßig aktiviert.
- Laufende und neu erzeugte TeamSpeak-, Mumble- und TeamTalk-Wiedergabestreams werden während aktivem VoIP-Papagei regelmäßig nachgezogen.
- Beim Stoppen werden umgeleitete Streams wieder auf ihren ursprünglichen Ausgang zurückgesetzt.
- Channel Commander für Funk- und VoIP-Papagei thread-sicher über ein Qt-Signal umgesetzt.
- Channel Commander wird nur während der Papagei-Rückgabe gesetzt und danach wieder entfernt.
- Fehlerhafte bzw. aus Worker-Threads nicht ausgeführte `QTimer.singleShot()`-Umschaltung wurde ersetzt.

## 0.5.9.38 – VoIP-Papagei: dedizierter RX-Pfad erzwungen

- Im Normalbetrieb lauscht der VoIP-Papagei jetzt fest auf `funkgateway_voip_parrot_rx.monitor`.
- Alte gespeicherte Mikrofon-/EasyEffects-Quellen können dadurch nicht mehr unbemerkt als Papagei-Eingang aktiv werden.
- Neue Option **„Expertenquelle verwenden“** für Sonderfälle.
- Die freie Quellenauswahl ist nur bei aktivierter Expertenoption freigeschaltet.
- Standard bleibt: VoIP-Ausgang → `FunkGateway_VoIP_Parrot_RX`; Rückgabe → `FunkGateway_VoIP_Parrot_Input`.

# FunkGateway UI 0.5.9.38

- Neuer dedizierter VoIP-Empfangspfad `FunkGateway_VoIP_Parrot_RX`.
- Im VoIP-Client wird `FunkGateway_VoIP_Parrot_RX` als Wiedergabegerät gewählt.
- Der VoIP-Papagei lauscht standardmäßig auf `funkgateway_voip_parrot_rx.monitor`.
- Der Rückweg bleibt getrennt über `FunkGateway_VoIP_Parrot_Input` als Mikrofon/Aufnahmegerät.
- Dadurch gelangt das lokale physische Mikrofon nicht automatisch in die VoIP-Papagei-Aufnahme.
- Die bisherige freie Quellenauswahl bleibt als Fallback für Sonderfälle verfügbar.
- Globales Desktop-/VoIP-Audiorouting wird weiterhin nicht verändert.

# FunkGateway UI 0.5.9.34

- VoIP-Papagei: fehlendes `import os` für das Playback-Routing behoben.
- Playback-Fehler lassen den VoIP-Papagei nicht mehr in einem Wiedergabezustand hängen.
- Bei Fehler/Abbruch werden Aufnahme- und Wiedergabeprozess beendet und die temporäre WAV gelöscht.
- Der Papagei wird anschließend sauber in den Idle-Zustand zurückgesetzt und kann erneut gestartet werden.

# 0.5.9.33 – VoIP-Papagei Routing

- VoIP-Papagei-Wiedergabe wird gezielt auf `funkgateway_voip_parrot` geroutet.
- `PULSE_SINK=funkgateway_voip_parrot` wird zusätzlich gesetzt, um PipeWire/PulseAudio-Routing zuverlässiger zu machen.
- Fallback verschiebt ausschließlich den einzelnen `paplay`-Wiedergabestream per `pactl move-sink-input`, falls die Ausgabe zunächst am Standard-Sink landet.
- Der globale Standard-Sink wird nicht verändert. Nach Stop/Ende des VoIP-Papageis bleibt das ursprüngliche Desktop-/VoIP-Audiorouting unverändert.

# 0.5.9.33 – Temporäre WAVs des VoIP-Papageis

- Temporäre VoIP-Papagei-Aufnahme wird nach erfolgreicher Wiedergabe sofort gelöscht.
- Aufräumen erfolgt zusätzlich beim Stoppen, beim Neustart des VoIP-Papageis und im Fehler-/Abbruchfall.
- Keine dauerhafte Speicherung der gesprochenen VoIP-Durchgänge.

# 0.5.9.31 – Plattformunabhängiger VoIP-Papagei

- Neuer eigener Reiter **VoIP-Papagei** ausschließlich im PC-/VoIP-Modus.
- Der vorhandene PC-Papagei bleibt unverändert ein lokaler Mikrofontest.
- Der Funk-Papagei bleibt davon vollständig getrennt.
- Plattformneutraler Audio-Pfad für TeamSpeak, Mumble, TeamTalk und weitere VoIP-Clients.
- Eigener virtueller Mikrofoneingang `FunkGateway_VoIP_Parrot_Input`.
- Frei wählbare VoIP-Audio-Eingangsquelle.
- Einstellbare Spracherkennungsschwelle.
- Einstellbarer Vorlaufpuffer, damit der Anfang kurzer Durchgänge nicht verloren geht.
- Einstellbarer Nachlauf zur Erkennung des Sprachendes.
- Einstellbare Pause vor der Rückgabe.
- Einstellbare **maximale Sprechzeit** pro Durchgang.
- Einstellbare Rückkopplungssperre nach der Wiedergabe.
- Während der eigenen Wiedergabe wird nicht erneut aufgenommen.

# FunkGateway UI 0.5.9.33 – Debian-12-Testbuild

- Fehler beim Betriebsartwechsel behoben: Der PC-/TeamSpeak-Haken **„Channel Commander beim Sprechen automatisch setzen“** bleibt jetzt erhalten, wenn kurz in den Funk-Gateway-Modus und anschließend zurück in den PC-Modus gewechselt wird.
- Beim Wechsel in den Funk-Gateway-Modus wird nur noch der aktuelle Channel-Commander-Laufzeitzustand neu synchronisiert; die gespeicherte PC-Einstellung wird nicht mehr überschrieben.
- Die bestehende modusabhängige **Einrichtung** und der PC-/Gateway-Wizard aus 0.5.9.29 bleiben unverändert erhalten.

## 0.5.9.29 – Debian-12-Testbuild

- **Einrichtung** ist jetzt in beiden Betriebsarten sichtbar: Funk-Gateway und PC / TeamSpeak.
- Der Inhalt von **Einrichtung** passt sich an die gewählte Betriebsart an.
- Funk-Gateway: Audio, PTT/Modem, RX-Erkennung, TeamSpeak/Mumble, Rufzeichen, Papagei, DTMF, Diagnose und Sicherung.
- PC / TeamSpeak: Desktop-Audio, TeamSpeak/ClientQuery, PC-Papagei, Channel Commander, Selbsttest/Diagnose, Profile und Konfigurationssicherung.
- Der Einrichtungsassistent ist jetzt wirklich modusabhängig.
- PC-Wizard: **Willkommen → Audio → TeamSpeak → Papagei → Channel Commander → Test → Fertig**.
- Der PC-Wizard fragt keine Funkhardware, PTT, RX-Erkennung, Rufzeichen oder DTMF-Funksteuerung ab.
- Gateway-Wizard: **Willkommen → Audio → PTT / Modem → RX-Erkennung → TeamSpeak / Mumble → Rufzeichen / Papagei / DTMF → Gesamttest → Fertig**.
- PC-Selbsttest prüft PC-Audio und TeamSpeak, ohne Funk-Ausgang, Funk-RX oder PTT als Fehler zu melden.
- TeamSpeak-Verbindungstest aktualisiert auch die Statusanzeige im PC-/TeamSpeak-Reiter.
- Versionskennung in `funkgateway/__init__.py` auf 0.5.9.29 korrigiert.
- PTT wird durch den Einrichtungsassistenten niemals automatisch betätigt.
- Shellskripte werden im Debian-12-ZIP mit Unix-Ausführungsrechten gespeichert.

## 0.5.9.28 – Update-Installer und Schnellstarter-Automatik
- Der interne GitHub-Updater kann ein geprüftes Release nach dem Download jetzt automatisch installieren.
- Nach dem Entpacken werden verlorene ZIP-Ausführungsrechte automatisch wiederhergestellt (`+x` für Shell-Skripte).
- Neue Option **„Nach Download automatisch installieren“**.
- Neue Option **„Schnellstarter auf neue Version aktualisieren“**.
- Nach erfolgreicher SHA256-Prüfung startet FunkGateway den passenden Distributions-Installer in einem grafischen Terminal.
- Eine erforderliche `sudo`-Passwortabfrage findet sichtbar im Terminal statt; FunkGateway speichert oder verarbeitet kein sudo-Passwort.
- Nach erfolgreicher Installation kann `install-desktop.sh` automatisch ausgeführt werden.
- Der Desktop-/Menüeintrag zeigt dadurch direkt auf den neuen Versionsordner.
- Die bisherige Version bleibt als Rückfallmöglichkeit erhalten.
- `~/.config/funkgateway-ui` bleibt unverändert und wird von der neuen Version weiterverwendet.
- Wenn kein unterstütztes Terminal gefunden wird, erhält der Benutzer einen klaren manuellen Installationshinweis.

# Changelog

## Release 0.6.23

- erster nativer Mumble-Client direkt in FunkGateway Linux
- neuer Mumble-Untertab „Native Client“
- FunkGateway kann sich selbst mit einem Mumble-Server verbinden; Desktop-Mumble ist dafür nicht erforderlich
- Server, Port, Nickname, Passwort und optionaler Start-Channel
- direkte Mumble-Wiedergabe auf auswählbarem Linux-Audioausgang
- PC-User-Mikrofon-PTT direkt aus FunkGateway
- Channel-Liste mit Nutzerzahlen und direktem Wechsel
- Teilnehmerliste mit farbigem Mundstatus:
  - grün = schweigt
  - orange = eigener TX
  - rot = anderer Sprecher
  - blau = Whisper
- aktiver Channel und aktive Sprecher werden live angezeigt
- Linux-Mumble-Zertifikate können direkt erzeugt und für die native Verbindung verwendet werden
- bisherige lokale D-Bus-, Ice-/SSH- und Bridge-Adminfunktionen bleiben vollständig erhalten
- Installer ergänzt libopus/opuslib, pymumble_py3, protobuf und cryptography
- venv-Reparatur installiert die neuen nativen Mumble-Abhängigkeiten ebenfalls

## 0.6.22 – FRN-Kompatibilität aus Windows zurückportiert

- FRN-Stadtfix auch unter Linux: leeres PC-Stadtfeld sendet exakt `CT=- -`
- eingetragene Stadt wird unverändert gesendet, ohne angehängtes `- -`
- `CL=2` koppelt automatisch `BC=PC Only`, `CL=0` automatisch `BC=Crosslink`
- leerer VX-Fallback auf `2014003` korrigiert
- FRN-Audio startet erst nach erfolgreicher Login-Stufe 2
- nach erfolgreichem Login wird zusätzlich zu `RX0` auch `ST:0` gesendet
- Audio-Worker werden bei BLOCK/Loginfehlern und beim Trennen sauber beendet
- Linux-Audioweg selbst bleibt unverändert

- Test 14: modusabhängiges VoIP-Audio-Routing ergänzt. Unterstützte Sprachclients werden jetzt beim Wechsel automatisch auf die passenden RX/TX-Geräte gesetzt: PC-User auf die aktuellen Desktop-Standardgeräte, Funk-Gateway auf `FunkGateway_TX`/`FunkGateway_RX_Input`, VoIP-Papagei auf die dedizierten Papagei-RX/TX-Geräte. Dadurch bleiben keine Papagei-Routen mehr im Gateway hängen; numerische IDs werden weiterhin nicht fest verdrahtet.

## 0.5.9.28 – Kompaktes und ausführliches Protokoll
- Neue Checkbox **„Ausführliches Log“** im Reiter **Protokoll**.
- Standard ist aus: Die Anzeige konzentriert sich auf wichtige Grundfunktionen.
- Im Kompaktmodus sichtbar bleiben unter anderem PTT EIN/AUS, TeamSpeak-/Mumble-Sprecher, DTMF-Befehle, Papagei-Aufnahme/Wiedergabe, Raum-/Betriebsartwechsel, Schutzfunktionen sowie Warnungen und Fehler.
- Mit aktivierter Checkbox erscheinen zusätzlich technische Ablauf- und Diagnosemeldungen.
- Die gespeicherte Logdatei bleibt immer vollständig; der Haken beeinflusst nur die Bildschirmdarstellung.
- Einstellung wird gespeichert und beim nächsten Start wiederhergestellt.

## 0.5.9.18 – Harte Audio-Isolation im Papageibetrieb
- Praxisfehler behoben: Laufendes TeamSpeak-/Mumble-Audio konnte trotz vorheriger Sperren gemeinsam mit dem Papagei auf HF erscheinen.
- Bei aktivem **„VoIP während Papageibetrieb stummschalten“** wird der komplette `FunkGateway_TX.monitor → Funkgeräte-Ausgang`-Bridge-Ausgang gesperrt.
- Interne Papagei-, Papageibaken- und DTMF-Vollzugsmeldungs-WAVs umgehen in diesem Modus `FunkGateway_TX` und werden direkt auf den gewählten Funkgeräte-Ausgang gespielt.
- Die Sink-Input-Stummschaltung bleibt als zweite Schutzebene erhalten.
- Feldtest bestätigt die Trennung von laufendem TeamSpeak und Papagei-Aussendung.

## 0.5.9.17 – Zusätzliche VoIP-Sink-Input-Sperre
- Bekannte VoIP-Sink-Inputs auf `FunkGateway_TX` werden im Papageibetrieb tatsächlich stummgeschaltet.
- Erfasst werden TeamSpeak, Mumble, FRN, Zello und Discord.
- Neue Wiedergabestreams werden vom Routing-Wächter ebenfalls berücksichtigt.
- Beim Verlassen des Papageibetriebs werden nur Streams wieder freigegeben, die FunkGateway selbst stummgeschaltet hat.

## 0.5.9.16 – PTT-Nachlauf für Vollzugsmeldungen
- Einstellbarer PTT-Nachlauf nach Ende der Vollzugsmeldungs-WAV.
- Standardwert 2500 ms, Wertebereich 0 bis 5000 ms.
- Verhindert, dass im virtuellen PipeWire/PulseAudio-Pfad gepufferte Audioanteile am Ende abgeschnitten werden.
- Feldtest bestätigt vollständige `*91#`- und `*90#`-Bestätigungen.

## 0.5.9.15 – Vollzugsmeldungs-WAV vollständig abspielen
- Vollzugsmeldungen überwachen den tatsächlichen `paplay`-Prozess.
- PTT bleibt bis zum Ende der WAV aktiv.
- Verhindert abgeschnittene längere Bestätigungsansagen.

## 0.5.9.14 – `*91#` nach Funkende freigegeben
- Fehler behoben, durch den „Papagei aktiv“ nach `*91#` dauerhaft auf Funkende warten konnte.
- DTMF-Steuerträger wird beim Übergang in den Papageibetrieb sauber freigegeben.
- Vollzugsmeldung kann direkt nach Funkende senden.

## 0.5.9.13 – Betriebsart-Bestätigung vor Papagei-Aufnahme
- Betriebsart-Vollzugsmeldungen erhalten Priorität vor einer neuen Papagei-Aufnahme.
- Laufende/stale Papagei-Aufnahmen können für eine DTMF-Bestätigung verworfen werden.
- Neue Papagei-Aufnahme startet erst nach Ende der ausstehenden Betriebsart-Bestätigung.

## 0.5.9.12 – DTMF-ACK-Zustand stabilisiert
- DTMF-Steuerdurchgänge lösen keinen normalen Rogerbeep mehr aus.
- Wartende Betriebsart-Bestätigungen werden entprellt.
- Neuester Betriebsartbefehl gewinnt; ältere wartende Bestätigungen werden verworfen.
- Kanal-frei-Erkennung für Vollzugsmeldungen korrigiert.

## 0.5.9.11 – DTMF/Papagei-Aktivierungsrennen behoben
- `*91#` wird nicht mehr als erster Papagei-Durchgang aufgenommen.
- Papagei wartet nach DTMF-Aktivierung auf echtes Funkende.
- Vorlaufpuffer wird beim Betriebsartwechsel geleert.

## 0.5.9.10 – TOTP-QR-Code
- Lokale QR-Code-Erzeugung aus der aktuellen `otpauth://`-URI.
- Nutzung von `qrencode`, kein externer Webdienst.
- Sicherheitswarnung wegen enthaltenem TOTP-Geheimnis.

## 0.5.9.9 – Schutz des TOTP-Geheimnisses
- Sicherheitsabfrage vor dem Erzeugen eines neuen TOTP-Geheimnisses.
- Standardauswahl ist „Nein“.
- Bestehende Authenticator-Einrichtung bleibt bei Abbruch erhalten.

## 0.5.9.8 – TOTP-AUTH
- TOTP als alternatives AUTH-Verfahren neben statischer PIN.
- RFC-6238-kompatibel, Standard 6 Stellen / 30 Sekunden / Toleranz ±1.
- Replay-Schutz für bereits erfolgreich verwendete Zeitschritte.
- `otpauth://`-URI wird erzeugt.

## 0.5.9.7 – Optionale PIN-AUTH
- DTMF-Befehle können einzeln mit AUTH-Pflicht versehen werden.
- Anmeldung über `*00*PIN#`, Logout über `*00*0#`.
- Zeitlich begrenztes AUTH-Fenster, Fehlversuchsgrenze und Sperrzeit.
- PIN wird mit PBKDF2-HMAC-SHA256 und zufälligem Salt gespeichert.
- AUTH-Daten werden im Log maskiert.

## 0.5.9.3 bis 0.5.9.6 – Funk-Vollzugsmeldungen
- Optionale WAV-Bestätigungen nach ausgeführten DTMF-Befehlen.
- Getrennte Ansagen für Papagei und VoIP sowie allgemeine Bestätigung für weitere Befehle.
- TX-Belegungsprüfung und Fehlerbehandlung stabilisiert.

## 0.5.9.2 – DTMF-Code-Liste als PDF
- Export einer druckbaren DTMF-Code-Liste direkt aus FunkGateway.

## 0.5.9.1 – DTMF-Erkennung verbessert
- Goertzel-Auswertung auf exakte DTMF-Frequenzen.
- Erkennung insbesondere für Ziffer `4` korrigiert.

## 0.5.9.0 – DTMF-Fernsteuerung
- DTMF-Erkennung ausschließlich auf echtem Funk-RX.
- Standardformat `*...#`.
- DTMF-Steuerfolgen werden während der Eingabe nicht zu VoIP übertragen.
- Konfigurierbare Befehle für Papagei/VoIP, TeamSpeak/Mumble Mute/Deaf und je fünf Raumwechsel.

## 0.5.7.0
- Selbstrücklauf-Schutz erweitert.
- Rufzeichenbake und Update-Funktion erweitert.
- Einstellungen und Hilfe ergänzt.

## 0.5.6.20
- Erster öffentlicher GitHub-Release.
- TeamSpeak-/Mumble-Integration, Audio-Routing, PTT, Schutzfunktionen und VoIP-HF-Sprachfilter.
