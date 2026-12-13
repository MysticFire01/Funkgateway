
from funkgateway.audio_latency import get_audio_latency
import os
import math
import array
import wave
import signal
import threading
import re
import subprocess
"""Main graphical user interface for FunkGateway.

The UI deliberately uses plain language.  Most radio operators should be able
to configure the gateway without knowing how PipeWire, serial devices or GPIO
work internally.
"""
import json, subprocess, time, shutil, webbrowser, html, hashlib, hmac, secrets, base64, struct, zipfile, platform
from datetime import datetime
from pathlib import Path
from PySide6.QtWidgets import (
    QGroupBox,QApplication,QCheckBox,QComboBox,QFileDialog,
    QFormLayout,QHBoxLayout,QLabel,QLineEdit,QMainWindow,QMessageBox,QPushButton,
    QProgressBar,QScrollArea,QSpinBox,QTabWidget,QTextEdit,QTextBrowser,QVBoxLayout,QWidget,QListWidget,
    QDialog,QDialogButtonBox,QInputDialog,QWizard,QWizardPage,QSizePolicy)
from PySide6.QtCore import QTimer, Qt, Qt, QMarginsF, Signal, QSize
from PySide6.QtGui import QTextDocument, QPageSize, QPageLayout, QPixmap, QIcon, QShortcut, QKeySequence
from PySide6.QtPrintSupport import QPrinter

try:
    import sounddevice as sd
    import soundfile as sf
except Exception:
    sd = sf = None

from .constants import (APP_NAME,VERSION,CFG_FILE, CFG_DIR,LOG_FILE,CW_FILE,DTMF_FILE,DEFAULT_WAV_DIR,
                        ID_RECORDING_FILE,ROGER_FILE,ensure_cfg)
from .ports import discover_serial_ports, friendly_port_name
from .ptt import DryPTT, SerialPTT, CM108PTT, GPIOPTT
from .audio import AudioBridge, RxActivityDetector, list_sinks, make_virtual_sink, make_rx_sink, make_rx_source
from .tones import make_cw, make_dtmf, make_roger_tone
from .helptext import HELP_HTML
from .update_notes import readable_changes
from .integrations.teamspeak import TeamSpeakClientQuery, read_default_api_key
from .integrations.mumble import MumbleLocalBackend, MumbleIceBackend, MumbleBridgeBackend
from .integrations.mumble_native_panel import MumbleNativePanel
from .integrations.frn_panel import FrnPanel
from .integrations.zello_panel import ZelloPanel
from .updates import fetch_latest_release, choose_asset, is_newer, download_and_prepare, launch_update_installer
from .theme import apply_theme as apply_app_theme, SCHEMES, MODE_COLORS, contrast_text
from .hotkeys import ModifierHoldWatcher, LocalPttHotkey
from .global_hotkey import GlobalPttHotkey


class AnalogSMeter(QWidget):
    """Compact analogue radio-style level meter used by the 0.6 dashboard.

    The input value is dBFS (-60..0).  Radio-like S markings are visual only;
    the exact dBFS value is always shown below the needle so PC/VoIP levels are
    not misrepresented as calibrated RF field strength.
    """
    def __init__(self,parent=None):
        super().__init__(parent)
        self._dbfs=-120.0
        self._accent="#2F80ED"
        self._caption="Audio"
        self.setMinimumHeight(118)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)

    def setLevel(self,dbfs):
        try: value=float(dbfs)
        except Exception: value=-120.0
        value=max(-120.0,min(0.0,value))
        if abs(value-self._dbfs) >= 0.2:
            self._dbfs=value
            self.update()

    def setAccent(self,color):
        color=str(color or "#2F80ED")
        if color != self._accent:
            self._accent=color
            self.update()

    def setCaption(self,text):
        text=str(text or "Audio")
        if text != self._caption:
            self._caption=text
            self.update()

    def paintEvent(self,event):
        from PySide6.QtGui import QPainter,QPen,QColor,QFont
        from PySide6.QtCore import QPointF,QRectF
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing,True)
        w=max(220,self.width()); h=self.height()
        bg=QColor("#171A1F")
        border=QColor("#3B424A")
        fg=QColor("#E9EEF5")
        muted=QColor("#98A2AD")
        accent=QColor(self._accent)
        p.setPen(QPen(border,1.2)); p.setBrush(bg)
        p.drawRoundedRect(QRectF(1,1,w-2,h-2),10,10)

        cx=w/2.0; cy=h-18.0; radius=min(w*0.40,h*0.78)
        start_deg=205.0; span_deg=130.0
        labels=[("S1",-54),("S3",-42),("S5",-30),("S7",-18),("S9",-9),("+20",-3)]
        p.setFont(QFont(self.font().family(),8))
        import math as _m
        for label,db in labels:
            frac=max(0.0,min(1.0,(db+60.0)/60.0))
            ang=_m.radians(start_deg+span_deg*frac)
            x1=cx+_m.cos(ang)*(radius-8); y1=cy+_m.sin(ang)*(radius-8)
            x2=cx+_m.cos(ang)*radius; y2=cy+_m.sin(ang)*radius
            p.setPen(QPen(muted,1.0)); p.drawLine(QPointF(x1,y1),QPointF(x2,y2))
            tx=cx+_m.cos(ang)*(radius-22); ty=cy+_m.sin(ang)*(radius-22)
            p.setPen(fg); p.drawText(QRectF(tx-19,ty-8,38,16),Qt.AlignCenter,label)

        shown=max(-60.0,min(0.0,self._dbfs))
        frac=(shown+60.0)/60.0
        ang=_m.radians(start_deg+span_deg*frac)
        nx=cx+_m.cos(ang)*(radius-27); ny=cy+_m.sin(ang)*(radius-27)
        p.setPen(QPen(accent,3.0)); p.drawLine(QPointF(cx,cy),QPointF(nx,ny))
        p.setBrush(accent); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(cx,cy),5,5)

        p.setPen(fg); p.setFont(QFont(self.font().family(),9,QFont.Bold))
        p.drawText(QRectF(10,6,w-20,20),Qt.AlignCenter,self._caption)
        db_text="< -60 dBFS" if self._dbfs < -60.0 else f"{self._dbfs:.1f} dBFS"
        p.setFont(QFont(self.font().family(),8))
        p.setPen(muted); p.drawText(QRectF(10,h-24,w-20,18),Qt.AlignCenter,db_text)


class MainWindow(QMainWindow):
    parrotCommanderRequested = Signal(bool, str)

    def __init__(self, *, restored_startup=False):
        super().__init__()
        self._restored_startup = bool(restored_startup)
        self._restore_transmission_blocked = self._restored_startup
        self.setWindowTitle(f"{APP_NAME} {VERSION}")
        self.resize(980, 720)
        self.setMinimumSize(720, 520)
        self.ptt=None; self.bridge=None; self.rx_detector=None; self.tx=False; self.tx_since=None
        self.pending_id=False; self.last_id=time.monotonic(); self.last_route_check=0.0
        self.rx_was_active=False; self.rx_ignore_until=0.0
        self.roger_busy=False; self.roger_proc=None; self.roger_pending_token=0

        # Independent VoIP-to-RF transmission session.
        from funkgateway.voip_tx_session import VoipTxSession

        self.voip_tx_session = VoipTxSession()
        self.voip_roger_proc = None

        # Cached speaker state: unknown until confirmed.
        self.voip_roger_route_cache = (None, 0.0)
        self.voip_speaker_cache = {
            "teamspeak": (None, 0.0),
            "mumble_external": (None, 0.0),
        }
        self.last_roger_time=0.0
        self.outgoing_audio_active=False
        # Sink-input IDs that FunkGateway itself muted while Papagei mode
        # was active. Only these streams are unmuted again when leaving Papagei.
        self.parrot_muted_voip_streams=set()
        # Allgemeiner HF-Exklusivschutz für interne Baken/Ansagen. Während
        # eines geschützten Durchgangs werden bekannte VoIP-Wiedergabeströme
        # vom HF-Weg getrennt und danach exakt wieder freigegeben.
        self.rf_exclusive_tokens={}
        self.rf_exclusive_seq=0
        self.rf_exclusive_active=False

        # DTMF-Fernsteuerung (0.5.9.x)
        self.dtmf_session_active=False
        self.dtmf_session_muted=False
        self.dtmf_buffer=""
        self.dtmf_session_started=None
        self.dtmf_last_digit=None
        self.dtmf_release_token=0
        self.dtmf_parrot_wait_rx_free=False
        self.dtmf_control_rx_active=False
        self.dtmf_ack_waiting_labels=set()
        self.dtmf_mode_ack_generation=0
        self.dtmf_mode_ack_pending=False

        # Optional DTMF authentication. AUTH applies to the gateway globally
        # for a limited time because classic RF/DTMF has no sender identity.
        self.dtmf_auth_active_until=0.0
        self.dtmf_auth_fail_count=0
        self.dtmf_auth_locked_until=0.0
        self.dtmf_auth_pin_salt=""
        self.dtmf_auth_pin_hash=""
        self.dtmf_auth_expiry_logged=False
        self.dtmf_totp_secret=""
        self.dtmf_totp_last_counter=-1

        # Optional integrations never own the audio/PTT core. If TeamSpeak is
        # unavailable, FunkGateway must continue to work normally.
        self.ts_client=TeamSpeakClientQuery()
        self.ts_commander_wanted=False
        self.ts_commander_state=False
        self.ts_commander_needs_sync=True
        self.parrot_commander_hold=False
        self.parrot_commander_hold_source=""
        self.ts_last_status=None
        self.ts_last_speakers=None
        self.ts_last_channel=None
        self.parrotCommanderRequested.connect(self._apply_parrot_channel_commander)

        # Mumble uses the local client API for everyday status/speakers. Ice is
        # optional and only used for administrator-controlled server functions.
        self.mumble_local=MumbleLocalBackend()
        self.mumble_ice=MumbleIceBackend()
        self.mumble_bridge=MumbleBridgeBackend()
        self.mumble_last_poll=0.0
        self.mumble_last_status=None
        self.mumble_channels=[]
        self.protection_previous_mumble_channel=None
        self.protection_mumble_auto_move_active=False
        self.mumble_disturbance_rooms={}

        # Protection / operating-state module.  It is independent from any
        # specific VoIP integration; TeamSpeak can optionally add room-based
        # protection and automatic moves.
        self.protection_muted=False
        self.protection_reason=""
        self.rx_active_since=None
        self.protection_unmute_due=None
        self.protection_waiting_for_rx_free=False
        self.protection_rx_free_since=None
        self.rx_last_db=-120.0
        self.protection_previous_ts_channel=None
        self.protection_auto_move_active=False
        self.protection_last_room_announcement=0.0
        self.protection_last_ts_check=0.0
        self.protection_ts_rooms={}
        self.protection_last_ts_server_key=None
        self.protection_announcement_busy=False
        self.protection_announcement_queue=[]
        self.protection_announcement_proc=None
        self.mumble_room_guard_until=0.0
        self.mumble_muted_sink_inputs=[]
        self.venv_repair_process=None
        self.venv_repair_log_handle=None
        self.venv_repair_log_path=None
        self.venv_repair_message=None
        self.voip_hf_last_block_log=0.0
        self.voip_hf_last_decision=""

        # Selbstrücklauf-Schutz.
        self.tx_source_hint=None
        self.active_tx_kind=None
        self.return_guard_until=0.0
        self.return_guard_candidate=False
        self.return_guard_rx_started=None
        self.return_guard_tx_ended=None
        self.return_events=[]
        self.return_guard_muted=False
        self.lost_passage_pending=False

        # Rufzeichenbake: Es kann immer nur genau eine fällige Bake geben.
        self.id_in_progress=False
        self.id_proc=None
        self.id_channel_free_since=None

        # Updatezustand.
        self.latest_release=None
        self.latest_release_asset=None

        # Papagei-/Echotest-Modus.
        self.parrot_recording=False
        self.parrot_playing=False
        self.parrot_rx_started=None
        self.parrot_proc=None
        self.parrot_pending_beacon=False
        self.parrot_beacon_in_progress=False
        self.parrot_beacon_proc=None
        self.parrot_beacon_free_since=None
        self.parrot_last_beacon=time.monotonic()
        self.parrot_beacon_retry_after=0.0
        self.parrot_temp_file=CFG_DIR / "papagei-temp.wav"
        self.parrot_raw_file=CFG_DIR / "papagei-temp.raw"
        self.parrot_raw_handle=None

        # Kontinuierliche RX-Aufnahme für den Papagei-Vorlaufpuffer.
        # 48 kHz, 16 Bit, Mono = 96.000 Byte/s.
        self.parrot_capture_proc=None
        self.parrot_capture_thread=None
        self.parrot_capture_stop=threading.Event()
        self.parrot_capture_lock=threading.Lock()
        self.parrot_prebuffer=bytearray()
        self.parrot_capture_source=None
        self.parrot_capture_max_bytes=480000  # maximal 5 s
        self.parrot_cycle_active=False
        self.parrot_capture_fault_logged=False

        # RX, das innerhalb des Selbstrücklauf-Schutzfensters beginnt, wird
        # zunächst gepuffert. Wird es lang genug für einen echten Durchgang,
        # kann es ohne Verlust des Anfangs zum Papagei-Durchgang hochgestuft werden.
        self.parrot_guard_buffering=False
        self.parrot_guard_prebuffer_bytes=0

        # Plattformunabhängiger VoIP-Papagei für den PC-/VoIP-Modus.
        # Er besitzt einen eigenen virtuellen Mikrofoneingang und ist bewusst
        # vollständig vom lokalen PC-Mikrofontest und vom Funk-Papagei getrennt.
        self.voip_parrot_thread=None
        self.voip_parrot_stop=threading.Event()
        self.voip_parrot_proc=None
        self.voip_parrot_play_proc=None
        self.voip_parrot_running=False
        self.voip_parrot_phase="idle"
        self.voip_parrot_status_text="Bereit"
        self.voip_parrot_last_seconds=0.0
        self.voip_parrot_dbfs=-120.0
        self.voip_parrot_temp_file=CFG_DIR / "voip-papagei-temp.wav"

        # 0.6 Dashboard-Livestatus für den PC-User.  Die Pegelanzeige läuft
        # über einen kleinen, gemeinsam nutzbaren Pulse/PipeWire-Capture und
        # verändert weder das Standardgerät noch TeamSpeak-Routing.
        self.pc_mic_monitor_proc=None
        self.pc_mic_monitor_thread=None
        self.pc_mic_monitor_stop=threading.Event()
        self.pc_mic_monitor_source=None
        self.pc_mic_dbfs=-120.0
        self.pc_mic_active=False
        self.ts_self_talking=False

        # Hauptsteuerung bleibt unabhängig vom gewählten Reiter immer sichtbar.
        # Dadurch sind Start/Stop/NOT-AUS/Rufzeichen auch bei kleinen Fenstern
        # oder sehr langen Einstellungsseiten sofort erreichbar.
        central=QWidget()
        central_layout=QVBoxLayout(central)
        central_layout.setContentsMargins(6,6,6,6)
        central_layout.setSpacing(6)

        controls=QWidget()
        controls_layout=QHBoxLayout(controls)
        controls_layout.setContentsMargins(0,0,0,0)
        controls_layout.setSpacing(6)

        self.operating_mode=QComboBox()
        self.operating_mode.setIconSize(QSize(24,24))
        self.operating_mode.addItem(self._mode_icon("pc"),"PC-User","pc")
        self.operating_mode.addItem(self._mode_icon("gateway"),"Funk-Gateway","gateway")
        self.operating_mode.addItem(self._mode_icon("radio_parrot"),"Funk-Papagei","radio_parrot")
        self.operating_mode.addItem(self._mode_icon("voip_parrot"),"VoIP-Papagei","voip_parrot")
        self.operating_mode.setToolTip(
            "PC-User: normaler PC-/TeamSpeak-Betrieb. Funk-Gateway: vollständiges Gateway. "
            "Funk-Papagei: Funk-RX aufnehmen und über Funk zurückgeben. "
            "VoIP-Papagei: VoIP-Audio aufnehmen und in den VoIP-Client zurückgeben."
        )
        controls_layout.addWidget(QLabel("Betriebsart:"))
        controls_layout.addWidget(self.operating_mode)

        self.start_main_btn=self.big("Gateway starten")
        self.start_main_btn.clicked.connect(self.start_gateway)
        self.stop_main_btn=self.big("Gateway stoppen")
        self.stop_main_btn.clicked.connect(self.stop_gateway)
        self.emergency_main_btn=self.big("NOT-AUS / PTT AUS")
        self.emergency_main_btn.clicked.connect(self.emergency)
        self.emergency_main_btn.setStyleSheet("font-weight: bold;")
        self.ident_main_btn=self.big("Rufzeichen jetzt senden")
        self.ident_main_btn.clicked.connect(self.send_id)

        # Native FRN Alpha: manuelle PTT bleibt außerhalb aller Tabs erreichbar.
        # Im Gatewaymodus wird sie bewusst vollständig ausgeblendet.
        self.frn_ptt_btn=self.big("FRN PTT")
        self.frn_ptt_btn.pressed.connect(self._frn_ptt_pressed)
        self.frn_ptt_btn.released.connect(self._frn_ptt_released)
        self.frn_ptt_btn.setToolTip("FRN-PTT. Halten oder Verriegeln wird unter Integration → FRN → Audio / PTT gewählt.")
        self.frn_ptt_timer=QTimer(self); self.frn_ptt_timer.setSingleShot(True); self.frn_ptt_timer.timeout.connect(self._frn_ptt_timeout)

        for b in (self.start_main_btn,self.stop_main_btn,self.emergency_main_btn,self.ident_main_btn,self.frn_ptt_btn):
            b.setMinimumHeight(48)
            controls_layout.addWidget(b)
        self.mumble_ptt_top_btn=self.big("Mumble PTT")
        self.mumble_ptt_top_btn.setMinimumHeight(48)
        self.mumble_ptt_top_btn.setToolTip(
            "Mumble-PTT gedrückt halten. Eigener Hotkey unter Integration → Mumble → Native Client."
        )
        self.mumble_ptt_top_btn.setEnabled(False)
        controls_layout.addWidget(self.mumble_ptt_top_btn)
        self.zello_ptt_top_btn=self.big("Zello PTT")
        self.zello_ptt_top_btn.setMinimumHeight(48)
        self.zello_ptt_top_btn.setEnabled(False)
        self.zello_ptt_top_btn.setToolTip("Zello-PTT halten. Hotkey im Zello-Reiter wählbar.")
        controls_layout.addWidget(self.zello_ptt_top_btn)

        self.start_main_btn.setToolTip("Gateway starten. Diese Hauptsteuerung bleibt in jedem Reiter sichtbar.")
        self.stop_main_btn.setToolTip("Gateway stoppen. Diese Hauptsteuerung bleibt in jedem Reiter sichtbar.")
        self.emergency_main_btn.setToolTip("Sofort PTT ausschalten. Der NOT-AUS bleibt in jedem Reiter sichtbar.")
        self.ident_main_btn.setToolTip("Rufzeichen/ID sofort senden. Diese Hauptsteuerung bleibt in jedem Reiter sichtbar.")

        self.gateway_controls=controls
        central_layout.addWidget(controls,0)

        # 0.6.0: kompakte Live-Statusleiste, in jedem Reiter sichtbar.
        self.live_status_bar=QLabel("Status wird geladen …")
        self.live_status_bar.setWordWrap(True)
        self.live_status_bar.setMinimumHeight(34)
        self.live_status_bar.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        central_layout.addWidget(self.live_status_bar,0)

        if self._restored_startup:
            self.restore_notice = QWidget()
            notice_layout = QHBoxLayout(self.restore_notice)
            notice_text = QLabel(
                "Einstellungen wiederhergestellt – "
                "Betrieb noch nicht freigegeben."
            )
            notice_text.setWordWrap(True)
            self.restore_notice_text = notice_text
            notice_layout.addWidget(notice_text, 1)
            self.restore_release_btn = QPushButton(
                "Betrieb freigeben"
            )
            self.restore_release_btn.clicked.connect(
                self._show_restore_release_dialog
            )
            notice_layout.addWidget(self.restore_release_btn)
            central_layout.addWidget(self.restore_notice, 0)

        self.tabs=QTabWidget()
        central_layout.addWidget(self.tabs,1)
        self.setCentralWidget(central)

        self.build_start(); self.build_setup(); self.build_audio(); self.build_ptt(); self.build_cos(); self.build_roger()
        self.build_ids(); self.build_tools(); self.build_pc_mode(); self.build_voip_parrot(); self.build_pc_moderation(); self.build_integrations(); self.build_dtmf(); self.build_protection(); self.build_appearance(); self.build_updates(); self.build_log(); self.build_help()
        self._make_all_tab_pages_scrollable()

        self._first_start = not CFG_FILE.exists()
        self.load_cfg()

        from funkgateway.audio_latency import set_audio_latency
        self._active_audio_latency = set_audio_latency(
            self._audio_latency_from_ui()
        )

        if self._first_start:
            self._load_banner_pixmap()
            self._banner_enabled_changed(self.banner_enabled.isChecked())
        self._apply_default_wavs()
        self.theme_mode.currentIndexChanged.connect(self._appearance_changed)
        self.color_scheme.currentIndexChanged.connect(self._appearance_changed)
        self.mode_colors.toggled.connect(self._appearance_changed)
        self.banner_enabled.toggled.connect(self._banner_enabled_changed)
        self._apply_theme_from_ui(save=False)
        self.operating_mode.currentIndexChanged.connect(self._operating_mode_changed)
        self._apply_operating_mode_ui()
        self._apply_simple_widget_visibility()
        self.refresh_profiles()
        self.update_start_status()
        if hasattr(self,"ts_api_key") and not self.ts_api_key.text().strip():
            key=read_default_api_key()
            if key:
                self.ts_api_key.setText(key)
        self.refresh_ports()
        self.refresh_audio_devices()
        self.refresh_pc_audio_devices()
        for combo,wanted in (
            (self.pc_parrot_input,getattr(self,"_wanted_pc_parrot_input",None)),
            (self.pc_parrot_output,getattr(self,"_wanted_pc_parrot_output",None)),
            (self.voip_parrot_input,getattr(self,"_wanted_voip_parrot_input",None))
        ):
            if wanted is not None:
                pos=combo.findData(wanted)
                if pos>=0:
                    combo.setCurrentIndex(pos)
        if hasattr(self,"pc_hw_port"):
            self._refresh_pc_hardware_ports()
            if self._is_pc_mode() and self.pc_hw_port_enable.isChecked() and self.pc_hw_port_restore.isChecked():
                self._apply_pc_hardware_port(log_result=False)
        if self._is_pc_mode():
            self._start_pc_mic_monitor()
        if self._needs_radio_stack():
            self.ensure_gateway_sink()
        if getattr(self,"_first_start",False):
            QTimer.singleShot(0,self._run_first_start_wizard)
            try:
                make_rx_source()
                self.log("FunkGateway_RX_Input ist als virtuelle Aufnahmequelle bereit.")
            except Exception as e:
                self.log(f"FunkGateway_RX_Input konnte nicht angelegt werden: {e}")
            self.refresh_audio_streams()
        else:
            self.log("PC / TeamSpeak: HF-Audio, PTT und virtuelle Funkgerätewege bleiben deaktiviert.")
        self.log(f"FunkGateway {VERSION} gestartet.")

        self.tick_timer=QTimer(self); self.tick_timer.timeout.connect(self.tick)
        if not self._restored_startup:
            self.tick_timer.start(250)
        self.integration_timer=QTimer(self); self.integration_timer.timeout.connect(self.poll_integrations)
        if not self._restored_startup:
            self.integration_timer.start(750)
        self.start_status_timer=QTimer(self); self.start_status_timer.timeout.connect(self.update_start_status)
        # Dashboard-Zustände (Mikrofon/Papagei/RX/TX) sollen sichtbar live
        # reagieren. 500 ms ist schnell genug für die Anzeige, ohne das UI zu fluten.
        self.start_status_timer.start(500)
        self.rx_hw_port_watchdog_timer=QTimer(self)
        self.rx_hw_port_watchdog_timer.timeout.connect(self._watch_rx_hardware_port)
        if not self._restored_startup:
            self.rx_hw_port_watchdog_timer.start(1000)
        self.pc_hw_port_watchdog_timer=QTimer(self)
        self.pc_hw_port_watchdog_timer.timeout.connect(self._watch_pc_hardware_port)
        if not self._restored_startup:
            self.pc_hw_port_watchdog_timer.start(1000)
        if not self._restored_startup and hasattr(self,"update_check_start") and self.update_check_start.isChecked():
            QTimer.singleShot(2500,lambda:self.check_for_updates(quiet=True))

    def big(self,text):
        b=QPushButton(text); b.setMinimumHeight(56); return b

    def _mode_icon(self,mode):
        names={"pc":"pc.svg","gateway":"gateway.svg","radio_parrot":"radio_parrot.svg","voip_parrot":"voip_parrot.svg"}
        path=Path(__file__).resolve().parent / "icons" / names.get(mode,"gateway.svg")
        return QIcon(str(path))

    def _apply_mode_visual_identity(self):
        mode=self._mode()
        if hasattr(self,"start_mode_icon"):
            self.start_mode_icon.setPixmap(self._mode_icon(mode).pixmap(52,52))
        if not hasattr(self,"start_mode_note"):
            return
        palette=getattr(self,"current_theme_palette",None) or {}
        use_mode=not hasattr(self,"mode_colors") or self.mode_colors.isChecked()
        color=MODE_COLORS.get(mode,palette.get("accent","#2F80ED")) if use_mode else palette.get("accent","#2F80ED")
        panel=palette.get("panel_alt","#EAF0F5")
        text=palette.get("text","#18212A")
        border=palette.get("border","#C7D0D9")
        self.start_mode_note.setStyleSheet(
            f"font-weight:600; padding:8px 11px; border-radius:8px; "
            f"background:{panel}; color:{text}; border:1px solid {border}; border-left:5px solid {color};"
        )
        self._update_mode_cards()
        if hasattr(self,"live_status_bar"):
            self.live_status_bar.setStyleSheet(
                f"padding:7px 10px; border-radius:8px; border-left:5px solid {color}; "
                f"background:{palette.get('panel','#FFFFFF')}; color:{palette.get('text','#18212A')}; font-weight:600;"
            )
        self._apply_mode_tab_color()

    def _mode_title(self,mode=None):
        mode=mode or self._mode()
        return {
            "pc":"PC-User",
            "gateway":"Funk-Gateway",
            "radio_parrot":"Funk-Papagei",
            "voip_parrot":"VoIP-Papagei",
        }.get(mode,"Funk-Gateway")

    def _select_mode_from_card(self,mode):
        idx=self.operating_mode.findData(mode)
        if idx>=0 and idx!=self.operating_mode.currentIndex():
            self.operating_mode.setCurrentIndex(idx)

    def _update_mode_cards(self):
        if not hasattr(self,"mode_cards"):
            return
        palette=getattr(self,"current_theme_palette",None) or {}
        panel=palette.get("panel_alt","#EAF0F5")
        text=palette.get("text","#18212A")
        border=palette.get("border","#C7D0D9")
        active=self._mode()
        use_mode=not hasattr(self,"mode_colors") or self.mode_colors.isChecked()
        for mode,button in self.mode_cards.items():
            color=MODE_COLORS.get(mode,palette.get("accent","#2F80ED")) if use_mode else palette.get("accent","#2F80ED")
            # Bewusst nur Qt-QSS-Basisproperties verwenden. Einige ältere
            # Qt/PySide6-Builds melden bei CSS-Shorthand/text-align auf
            # QPushButton sonst "Could not parse stylesheet".
            if mode==active:
                button.setStyleSheet(
                    f"background-color: {panel}; color: {text}; "
                    f"border: 2px solid {color}; border-radius: 10px; "
                    "padding: 10px; font-weight: bold;"
                )
            else:
                button.setStyleSheet(
                    f"background-color: {panel}; color: {text}; "
                    f"border: 1px solid {border}; border-radius: 10px; "
                    "padding: 10px; font-weight: bold;"
                )

    def _apply_mode_tab_color(self):
        """Colour the selected tab with the active operating-mode colour."""
        palette=getattr(self,"current_theme_palette",None) or {}
        use_mode=not hasattr(self,"mode_colors") or self.mode_colors.isChecked()
        color=MODE_COLORS.get(self._mode(),palette.get("accent","#2F80ED")) if use_mode else palette.get("accent","#2F80ED")
        fg=contrast_text(color)
        # Apply to the main tabs and nested tab widgets. Inactive tabs continue
        # to inherit the selected light/dark theme from the application QSS.
        tabs=[self.tabs] if hasattr(self,"tabs") else []
        tabs += [t for t in self.findChildren(QTabWidget) if t not in tabs]
        qss=(
            f"QTabBar::tab:selected {{ background-color: {color}; color: {fg}; "
            f"border: 1px solid {color}; }}"
        )
        for tab in tabs:
            tab.setStyleSheet(qss)

    def _status_badge_style(self,state="neutral"):
        """Quiet dashboard card with a semantic accent stripe."""
        palette=getattr(self,"current_theme_palette",None) or {}
        accents={
            "ok":"#2E9D57", "active":"#27AE60", "wait":"#D99018",
            "warn":"#F2994A", "error":"#C62828", "special":"#9B51E0",
            "neutral":palette.get("border","#C7D0D9"),
        }
        accent=accents.get(state,accents["neutral"])
        bg=palette.get("panel_alt","#EAF0F5")
        fg=palette.get("text","#18212A")
        border=palette.get("border","#C7D0D9")
        return (
            f"padding:9px 11px; border-radius:9px; border:1px solid {border}; "
            f"border-left:5px solid {accent}; background:{bg}; color:{fg}; font-weight:700;"
        )

    def _dashboard_card_style(self,mode=None,state="normal"):
        """Mode-coloured dashboard card.

        The four operating modes keep their own visual identity on the Start
        dashboard: PC blue, gateway green, radio parrot orange and VoIP parrot
        violet.  Only real errors override the mode colour with red.
        """
        mode=mode or self._mode()
        palette=getattr(self,"current_theme_palette",None) or {}
        use_mode=not hasattr(self,"mode_colors") or self.mode_colors.isChecked()
        accent=MODE_COLORS.get(mode,palette.get("accent","#2F80ED")) if use_mode else palette.get("accent","#2F80ED")
        if state=="error":
            accent="#C62828"
        elif state=="warn":
            accent="#F2994A"
        bg=palette.get("panel_alt","#EAF0F5")
        fg=palette.get("text","#18212A")
        border=palette.get("border","#C7D0D9")
        return (
            f"padding:9px 11px; border-radius:9px; border:1px solid {border}; "
            f"border-left:5px solid {accent}; background:{bg}; color:{fg}; font-weight:700;"
        )

    def _dashboard_main_state_style(self,mode=None):
        """Large mode-state card using the same colour identity as the mode tiles."""
        mode=mode or self._mode()
        palette=getattr(self,"current_theme_palette",None) or {}
        use_mode=not hasattr(self,"mode_colors") or self.mode_colors.isChecked()
        accent=MODE_COLORS.get(mode,palette.get("accent","#2F80ED")) if use_mode else palette.get("accent","#2F80ED")
        bg=palette.get("panel","#FFFFFF")
        fg=palette.get("text","#18212A")
        return (
            f"font-size:20px; font-weight:700; padding:8px; border:2px solid {accent}; "
            f"border-radius:10px; background:{bg}; color:{fg};"
        )

    @staticmethod
    def _pretty_hw_port(port):
        """Turn Pulse/PipeWire hardware port IDs into short dashboard labels."""
        value=str(port or "").strip()
        low=value.lower()
        if not value:
            return "—"
        known=(
            ("analog-input-linein","Line In"),
            ("analog-input-rear-mic","Rear Mic"),
            ("analog-input-front-mic","Front Mic"),
            ("analog-input-mic","Mic"),
            ("analog-input-headset-mic","Headset Mic"),
        )
        for needle,label in known:
            if needle in low:
                return label
        # Unknown port IDs remain recognizable, but lose the common prefix.
        return value.replace("analog-input-","").replace("-"," ").strip().title() or value

    def _choose_banner(self):
        path,_=QFileDialog.getOpenFileName(
            self,"Bannerbild auswählen","","Bilder (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if not path:
            return
        pix=QPixmap(path)
        if pix.isNull():
            QMessageBox.warning(self,"Banner","Das gewählte Bild konnte nicht geladen werden.")
            return
        self.banner_path.setText(path)
        self.banner_enabled.setChecked(True)
        self._load_banner_pixmap(path)
        self.save_cfg()

    def _clear_banner(self):
        self.banner_enabled.setChecked(False)
        self.banner_path.clear()
        self._banner_original_pixmap=QPixmap()
        if hasattr(self,"start_banner"):
            self.start_banner.clear()
            self.start_banner.hide()
        self.save_cfg()

    def _load_banner_pixmap(self,path=None):
        path=str(path if path is not None else (self.banner_path.text() if hasattr(self,"banner_path") else "")).strip()
        if not path:
            bundled=Path(__file__).resolve().parent / "assets" / "fgwui_default_banner.png"
            if bundled.is_file():
                path=str(bundled)
        self._banner_original_pixmap=QPixmap(path) if path else QPixmap()
        if not self._banner_original_pixmap.isNull():
            self._update_banner_pixmap()
        elif hasattr(self,"start_banner"):
            self.start_banner.clear()
            self.start_banner.hide()

    def _banner_enabled_changed(self,checked):
        if hasattr(self,"start_banner"):
            self.start_banner.setVisible(bool(checked and not getattr(self,"_banner_original_pixmap",QPixmap()).isNull()))
            if checked:
                self._update_banner_pixmap()
        if CFG_FILE.exists():
            self.save_cfg()

    def _update_banner_pixmap(self):
        if not hasattr(self,"start_banner") or not hasattr(self,"banner_enabled") or not self.banner_enabled.isChecked():
            return
        pix=getattr(self,"_banner_original_pixmap",QPixmap())
        if pix.isNull():
            return
        # Banner skaliert proportional mit der nutzbaren Fensterbreite.
        # Seitenverhältnis bleibt immer erhalten; keine Verzerrung/Abschneidung.
        # Nutze nahezu die gesamte Startseitenbreite. QLabel.width() kann direkt
        # nach dem Aufbau noch klein sein; deshalb dient die Tab-/Fensterbreite
        # als robuste zweite Quelle.
        label_w=max(0,self.start_banner.width()-4)
        tab_w=max(0,(self.tabs.width()-42) if hasattr(self,"tabs") else 0)
        win_w=max(0,self.width()-70)
        width=max(260,label_w,tab_w)
        width=min(width,win_w if win_w>0 else width)
        scaled=pix.scaledToWidth(width,Qt.SmoothTransformation)
        # Banner bleibt panoramisch und darf das Dashboard nicht verdrängen.
        max_h=max(100,min(245,int(self.height()*0.29)))
        if scaled.height()>max_h:
            scaled=pix.scaled(max(200,width),max_h,Qt.KeepAspectRatio,Qt.SmoothTransformation)
        self.start_banner.setPixmap(scaled)
        self.start_banner.setFixedHeight(scaled.height()+8)
        self.start_banner.show()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,"start_banner"):
            QTimer.singleShot(0,self._update_banner_pixmap)

    def _appearance_changed(self,*_args):
        self._apply_theme_from_ui(save=True)

    def _apply_theme_from_ui(self,save=False):
        if not hasattr(self,"theme_mode"):
            return
        app=QApplication.instance()
        self.current_theme_palette=apply_app_theme(app,self.theme_mode.currentText(),self.color_scheme.currentText())
        self._apply_mode_visual_identity()
        if hasattr(self,"theme_preview"):
            p=self.current_theme_palette
            self.theme_preview.setText(
                f"Vorschau – {self.theme_mode.currentText()} / {self.color_scheme.currentText()}\n"
                f"Akzent {p['accent']} • Text automatisch kontrastiert"
            )
            self.theme_preview.setStyleSheet(
                f"padding: 16px; border-radius: 10px; background-color: {p['accent']}; color: {p['accent_text']}; font-weight: bold;"
            )
        self._update_mode_cards()
        if hasattr(self,"start_banner"):
            self._update_banner_pixmap()
        if save and CFG_FILE.exists():
            self.save_cfg()

    def _make_all_tab_pages_scrollable(self):
        """Make settings pages safely scrollable on small windows / larger fonts.

        Do not force the page into a viewport that is narrower than its natural
        contents.  That used to clip the first/last characters of form labels on
        some Qt themes and DPI settings.  Horizontal scrolling is therefore
        available *only when needed*; normal-sized windows still behave exactly
        like before.
        """
        tabs=[self.tabs] + [t for t in self.findChildren(QTabWidget) if t is not self.tabs]
        # Deep/nested tabs first, then the main tab widget.
        for tab in reversed(tabs):
            current=tab.currentIndex()
            for i in range(tab.count()):
                page=tab.widget(i)
                if isinstance(page,QScrollArea):
                    continue

                # Give every page a little breathing room and let long form rows
                # wrap instead of painting underneath the viewport edge.
                widgets=[page] + page.findChildren(QWidget)
                for widget in widgets:
                    layout=widget.layout()
                    if layout is None:
                        continue
                    try:
                        margins=layout.contentsMargins()
                        layout.setContentsMargins(
                            max(10,margins.left()), max(8,margins.top()),
                            max(10,margins.right()), max(8,margins.bottom())
                        )
                    except Exception:
                        pass
                    if isinstance(layout,QFormLayout):
                        layout.setRowWrapPolicy(QFormLayout.WrapLongRows)
                        layout.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
                        layout.setHorizontalSpacing(max(10,layout.horizontalSpacing()))
                        layout.setVerticalSpacing(max(6,layout.verticalSpacing()))

                title=tab.tabText(i)
                icon=tab.tabIcon(i)
                tip=tab.tabToolTip(i)
                enabled=tab.isTabEnabled(i)
                tab.removeTab(i)
                scroll=QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
                scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
                scroll.setContentsMargins(2,2,2,2)
                scroll.setWidget(page)
                tab.insertTab(i,scroll,icon,title)
                tab.setTabEnabled(i,enabled)
                tab.setTabToolTip(i,tip)
            if current >= 0 and current < tab.count():
                tab.setCurrentIndex(current)

    def build_start(self):
        w=QWidget(); v=QVBoxLayout(w)
        self.start_title=QLabel(f"<div style='font-size:24px;font-weight:700'>FunkGateway {VERSION}</div><div>Linux Radio Gateway – Open Source</div>")
        self.start_title.setWordWrap(True)
        v.addWidget(self.start_title)

        # Optionales allgemeines Banner. Die Original-Pixmap bleibt erhalten und
        # wird in resizeEvent proportional an die aktuelle Fensterbreite angepasst.
        self.start_banner=QLabel()
        self.start_banner.setAlignment(Qt.AlignCenter)
        self.start_banner.setMinimumWidth(200)
        self.start_banner.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.start_banner.hide()
        v.addWidget(self.start_banner)

        mode_banner=QWidget(); mode_row=QHBoxLayout(mode_banner); mode_row.setContentsMargins(0,0,0,0)
        self.start_mode_icon=QLabel(); self.start_mode_icon.setFixedSize(58,58); self.start_mode_icon.setAlignment(Qt.AlignCenter)
        self.start_mode_note=QLabel(); self.start_mode_note.setWordWrap(True)
        mode_row.addWidget(self.start_mode_icon,0); mode_row.addWidget(self.start_mode_note,1)
        v.addWidget(mode_banner)

        # Vier direkt anklickbare Moduskacheln.
        self.mode_cards={}
        mode_cards_row=QHBoxLayout(); mode_cards_row.setSpacing(8)
        mode_meta=(
            ("pc","PC-User\nPC / TeamSpeak"),
            ("gateway","Funk-Gateway\nFunk ↔ VoIP"),
            ("radio_parrot","Funk-Papagei\nFunk aufnehmen / zurück"),
            ("voip_parrot","VoIP-Papagei\nVoIP aufnehmen / zurück"),
        )
        for mode,label in mode_meta:
            btn=QPushButton(self._mode_icon(mode),label)
            btn.setObjectName(f"modeCard_{mode}")
            btn.setIconSize(QSize(30,30)); btn.setMinimumHeight(64)
            btn.clicked.connect(lambda _checked=False,m=mode:self._select_mode_from_card(m))
            self.mode_cards[mode]=btn; mode_cards_row.addWidget(btn,1)
        v.addLayout(mode_cards_row)

        self.funk_rx_big=QLabel("FUNK KANAL FREI")
        self.funk_rx_big.setAlignment(Qt.AlignCenter)
        self.funk_rx_big.setMinimumHeight(54)
        self.funk_rx_big.setStyleSheet("font-size: 22px; font-weight: bold; padding: 8px; border: 2px solid #555; border-radius: 10px;")
        v.addWidget(self.funk_rx_big)

        # Kompaktes Dashboard: der Betriebszustand ist jetzt eine normale
        # Modulkachel statt einer zusätzlichen Vollbreitenkarte.
        dash=QHBoxLayout(); dash.setSpacing(8)
        self.gateway_state_big=QLabel("GATEWAY AKTIV")
        self.card_mode=self.gateway_state_big
        self.card_rx=QLabel("RX\n—"); self.card_tx=QLabel("TX\n—")
        self.card_voip=QLabel("VoIP\n—"); self.card_hw=QLabel("Audio-Port\n—")
        for card in (self.card_mode,self.card_rx,self.card_tx,self.card_voip,self.card_hw):
            card.setAlignment(Qt.AlignCenter); card.setWordWrap(True); card.setMinimumHeight(62)
            dash.addWidget(card,1)
        v.addLayout(dash)

        # Funktypisches Analoginstrument. Es zeigt je nach Betriebsart den
        # PC-Mikrofon-, Funk-RX- oder VoIP-RX-Pegel an.
        self.s_meter=AnalogSMeter()
        v.addWidget(self.s_meter)

        self.tx_lbl=QLabel("● PTT AUS"); self.cos_lbl=QLabel("● KANAL FREI")
        # Alte Fortschrittsanzeige bleibt intern als Signalziel bestehen, wird
        # aber nicht mehr dargestellt. Dadurch bleiben ältere Bridge-Signale kompatibel.
        self.meter=QProgressBar(); self.meter.setRange(0,100); self.meter.hide()
        v.addWidget(self.tx_lbl); v.addWidget(self.cos_lbl)
        self.start_controls_note=QLabel("Die Hauptsteuerung wird passend zur gewählten Betriebsart angezeigt.")
        self.start_controls_note.setWordWrap(True); self.start_controls_note.setStyleSheet("font-weight: bold; padding: 6px;")
        v.addWidget(self.start_controls_note)

        status_box=QGroupBox("Systemstatus")
        sf=QFormLayout(status_box)
        self.status_audio=QLabel("Audio: noch nicht geprüft")
        self.status_ptt=QLabel("PTT: noch nicht geprüft")
        self.status_voip=QLabel("VoIP: noch nicht geprüft")
        self.status_config=QLabel("Konfiguration: noch nicht geprüft")
        self.status_audio_caption=QLabel("Audio:"); self.status_ptt_caption=QLabel("PTT:")
        self.status_voip_caption=QLabel("VoIP:"); self.status_config_caption=QLabel("Konfiguration:")
        sf.addRow(self.status_audio_caption,self.status_audio); sf.addRow(self.status_ptt_caption,self.status_ptt)
        sf.addRow(self.status_voip_caption,self.status_voip); sf.addRow(self.status_config_caption,self.status_config)
        v.addWidget(status_box)
        v.addStretch(1)
        self.tabs.addTab(w,"Start")

    def build_appearance(self):
        w=QWidget(); v=QVBoxLayout(w)
        title=QLabel("<h2>Darstellung</h2><p>Farben, Hell-/Dunkelmodus und die visuelle Identität der vier Betriebsarten.</p>")
        title.setWordWrap(True); v.addWidget(title)

        box=QGroupBox("Theme und Farbschema"); f=QFormLayout(box)
        self.theme_mode=QComboBox(); self.theme_mode.addItems(["System","Hell","Dunkel"])
        self.color_scheme=QComboBox(); self.color_scheme.addItems(list(SCHEMES.keys()))
        self.mode_colors=QCheckBox("Eigene Modusfarben verwenden")
        self.mode_colors.setChecked(True)
        self.mode_colors.setToolTip("PC-User blau, Funk-Gateway grün, Funk-Papagei orange und VoIP-Papagei violett hervorheben.")
        f.addRow("Darstellung:",self.theme_mode)
        f.addRow("Farbschema:",self.color_scheme)
        f.addRow(self.mode_colors)
        v.addWidget(box)

        mode_box=QGroupBox("Modusfarben"); mh=QHBoxLayout(mode_box)
        for mode,label in (("pc","PC-User"),("gateway","Funk-Gateway"),("radio_parrot","Funk-Papagei"),("voip_parrot","VoIP-Papagei")):
            card=QLabel(label); card.setAlignment(Qt.AlignCenter); card.setMinimumHeight(48)
            c=MODE_COLORS[mode]; card.setStyleSheet(f"background:{c}; color:{contrast_text(c)}; border-radius:8px; font-weight:bold; padding:8px;")
            mh.addWidget(card)
        v.addWidget(mode_box)

        banner_box=QGroupBox("Startseiten-Banner")
        bf=QFormLayout(banner_box)
        self.banner_enabled=QCheckBox("Banner auf der Startseite anzeigen")
        self.banner_enabled.setChecked(True)
        self.banner_path=QLineEdit(); self.banner_path.setReadOnly(True)
        banner_buttons=QWidget(); bh=QHBoxLayout(banner_buttons); bh.setContentsMargins(0,0,0,0)
        choose_banner=QPushButton("Bild auswählen …"); choose_banner.clicked.connect(self._choose_banner)
        clear_banner=QPushButton("Banner entfernen"); clear_banner.clicked.connect(self._clear_banner)
        bh.addWidget(choose_banner); bh.addWidget(clear_banner); bh.addStretch(1)
        bf.addRow(self.banner_enabled); bf.addRow("Bilddatei:",self.banner_path); bf.addRow("",banner_buttons)
        banner_note=QLabel("Das Banner skaliert automatisch proportional mit der Fensterbreite. Das Seitenverhältnis bleibt erhalten.")
        banner_note.setWordWrap(True); bf.addRow("",banner_note)
        v.addWidget(banner_box)

        self.theme_preview=QLabel(); self.theme_preview.setAlignment(Qt.AlignCenter); self.theme_preview.setMinimumHeight(70)
        self.theme_preview.setWordWrap(True); v.addWidget(self.theme_preview)
        note=QLabel("Die Schriftfarbe auf Akzentflächen wird automatisch passend zum Hintergrund gewählt, damit die Oberfläche auch bei kräftigen Farben lesbar bleibt.")
        note.setWordWrap(True); v.addWidget(note)
        v.addStretch(1)
        self.tabs.addTab(w,"Darstellung")

    def build_setup(self):
        """Build the dedicated first-run/setup and maintenance page."""
        w=QWidget(); v=QVBoxLayout(w)

        self.setup_title=QLabel(
            "<h2>Einrichtung</h2>"
            "<p>Grundkonfiguration, Einrichtungsassistent und Wartungswerkzeuge. "
            "Der Reiter Start bleibt dadurch auf den laufenden Betrieb konzentriert.</p>"
        )
        self.setup_title.setWordWrap(True)
        v.addWidget(self.setup_title)

        self.setup_mode_note=QLabel()
        self.setup_mode_note.setWordWrap(True)
        v.addWidget(self.setup_mode_note)

        view_box=QGroupBox("Ansicht")
        vf=QVBoxLayout(view_box)
        self.view_level=QComboBox()
        self.view_level.addItem("Vereinfacht – tägliche Bedienung","simple")
        self.view_level.addItem("Voll – alle normalen Funktionen","full")
        self.view_level.addItem("Entwickler – Diagnose und Administration","developer")
        self.view_level.setCurrentIndex(1)
        self.view_level.setToolTip(
            "Vereinfacht: wichtigste Bedienung. Voll: alle Benutzerfunktionen. "
            "Entwickler: zusätzliche technische Einstellungen und Administration."
        )
        self.view_level.currentIndexChanged.connect(self._view_level_changed)
        vf.addWidget(QLabel("Umfang der Oberfläche:"))
        vf.addWidget(self.view_level)
        self.advanced_ui=QCheckBox("Erweiterte Einstellungen anzeigen")
        self.advanced_ui.setChecked(False)
        self.advanced_ui.setToolTip(
            "Standardmäßig zeigt FunkGateway nur die wichtigsten Einstellungen. "
            "Mit diesem Haken werden zusätzliche Experten- und Feinabstimmungs-Reiter eingeblendet."
        )
        self.advanced_ui.toggled.connect(self._advanced_ui_toggled)
        advanced_note=QLabel(
            "Für den normalen Gateway-Betrieb reichen die Grundeinstellungen. "
            "Erweiterte Werte bleiben erhalten und können jederzeit wieder eingeblendet werden."
        )
        advanced_note.setWordWrap(True)
        # Retain the legacy flag for other existing subsystems, but control it
        # exclusively through the new three-level display selector.
        self.advanced_ui.setVisible(False)
        advanced_note.setText(
            "Der Ansichtsmodus ändert nur die angezeigten Bedienelemente. "
            "Gespeicherte Konfigurationen bleiben vollständig erhalten."
        )
        vf.addWidget(advanced_note)
        v.addWidget(view_box)

        wizard_box=QGroupBox("Ersteinrichtung")
        wf=QVBoxLayout(wizard_box)
        self.setup_wizard_note=QLabel(
            "Der Assistent führt mit Zurück / Weiter Schritt für Schritt durch die zur Betriebsart passenden Einstellungen."
        )
        self.setup_wizard_note.setWordWrap(True)
        wizard_btn=QPushButton("Einrichtungsassistent starten")
        wizard_btn.setMinimumHeight(44)
        wizard_btn.clicked.connect(self.run_setup_assistant)
        wf.addWidget(self.setup_wizard_note)
        wf.addWidget(wizard_btn)
        v.addWidget(wizard_box)

        self.setup_gateway_box=QGroupBox("Funk-Gateway konfigurieren")
        ggf=QVBoxLayout(self.setup_gateway_box)
        gateway_note=QLabel(
            "Für den Funk-Gateway-Modus stehen Audio, PTT/Modem, RX-Erkennung, "
            "TeamSpeak/Mumble, Rufzeichen, Papagei und DTMF in den jeweiligen Einstellungsreitern bereit."
        )
        gateway_note.setWordWrap(True)
        ggf.addWidget(gateway_note)
        gateway_buttons=QHBoxLayout()
        for text_name, tab_name in (("Audio", "Audio-Automatik"),("PTT / Modem", "PTT / Modem"),("RX-Erkennung", "RX / Rogerbeep"),("Integrationen", "Integrationen")):
            btn=QPushButton(text_name)
            btn.clicked.connect(lambda _=False,t=tab_name:self._select_tab_by_title(t))
            gateway_buttons.addWidget(btn)
        ggf.addLayout(gateway_buttons)
        v.addWidget(self.setup_gateway_box)

        self.setup_pc_box=QGroupBox("PC / TeamSpeak konfigurieren")
        pcf=QVBoxLayout(self.setup_pc_box)
        pc_note=QLabel(
            "Im PC-/TeamSpeak-Modus konzentriert sich die Einrichtung auf Desktop-Audio, "
            "TeamSpeak/ClientQuery, Papagei-Test und Channel Commander. Funkhardware, PTT, RX und Rufzeichen entfallen."
        )
        pc_note.setWordWrap(True)
        pcf.addWidget(pc_note)
        pc_buttons=QHBoxLayout()
        pc_audio_btn=QPushButton("Audio / Papagei")
        pc_audio_btn.clicked.connect(lambda:self._select_tab_by_title("PC / TeamSpeak"))
        pc_ts_btn=QPushButton("TeamSpeak / ClientQuery")
        pc_ts_btn.clicked.connect(lambda:self._select_tab_by_title("Integrationen"))
        pc_test_btn=QPushButton("ClientQuery testen")
        pc_test_btn.clicked.connect(self.test_teamspeak)
        pc_cc_btn=QPushButton("Channel Commander")
        pc_cc_btn.clicked.connect(lambda:self._select_tab_by_title("PC / TeamSpeak"))
        for btn in (pc_audio_btn,pc_ts_btn,pc_test_btn,pc_cc_btn):
            pc_buttons.addWidget(btn)
        pcf.addLayout(pc_buttons)
        v.addWidget(self.setup_pc_box)

        maintenance=QGroupBox("Wartung und Diagnose")
        mf=QFormLayout(maintenance)

        selftest_btn=QPushButton("Selbsttest / Diagnose")
        selftest_btn.clicked.connect(lambda:self.run_self_test(show_dialog=True))

        self.encrypted_backup_btn=QPushButton(
            "Vollständige verschlüsselte Sicherung erstellen …"
        )
        self.encrypted_backup_btn.clicked.connect(
            self.export_encrypted_backup
        )

        self.backup_status_label=QLabel(
            "Noch keine Sicherung in dieser Sitzung erstellt."
        )
        self.backup_status_label.setWordWrap(True)
        self.backup_status_label.setTextFormat(
            Qt.TextFormat.PlainText
        )

        backup_btn=QPushButton("JSON-Export (unverschlüsselt)")
        backup_btn.clicked.connect(self.export_config_backup)
        restore_btn=QPushButton("JSON-Import")
        restore_btn.clicked.connect(self.import_config_backup)
        backup_row=QHBoxLayout()
        backup_row.addWidget(backup_btn)
        backup_row.addWidget(restore_btn)

        self.profile_combo=QComboBox()
        self.profile_combo.addItem("Keine gespeicherten Profile",None)
        save_profile_btn=QPushButton("Profil speichern")
        save_profile_btn.clicked.connect(self.save_profile)
        load_profile_btn=QPushButton("Profil laden")
        load_profile_btn.clicked.connect(self.load_profile)
        delete_profile_btn=QPushButton("Profil löschen")
        delete_profile_btn.clicked.connect(self.delete_profile)
        profile_actions=QHBoxLayout()
        profile_actions.addWidget(save_profile_btn)
        profile_actions.addWidget(load_profile_btn)
        profile_actions.addWidget(delete_profile_btn)

        diag_btn=QPushButton("Diagnosepaket erstellen")
        diag_btn.clicked.connect(self.create_diagnostic_bundle)

        mf.addRow(selftest_btn)
        mf.addRow(self.encrypted_backup_btn)

        self.encrypted_restore_btn = QPushButton(
            "Datensicherung wiederherstellen …"
        )
        self.encrypted_restore_btn.clicked.connect(
            self.import_encrypted_backup
        )
        mf.addRow(self.encrypted_restore_btn)
        mf.addRow("",self.backup_status_label)
        mf.addRow("Ältere Sicherungen:",backup_row)
        mf.addRow("Profil:",self.profile_combo)
        mf.addRow("",profile_actions)
        mf.addRow(diag_btn)

        maintenance_note=QLabel(
            "Profile und Sicherungen liegen lokal. Das Diagnosepaket entfernt bekannte "
            "API-Schlüssel, PIN-/TOTP-Geheimnisse und andere sensible Werte."
        )
        maintenance_note.setWordWrap(True)
        mf.addRow("",maintenance_note)
        v.addWidget(maintenance)
        v.addStretch(1)
        self.tabs.addTab(w,"Einrichtung")


    def _profile_dir(self):
        p=CFG_DIR / "profiles"
        p.mkdir(parents=True,exist_ok=True)
        try:
            p.chmod(0o700)
        except Exception:
            pass
        return p

    @staticmethod
    def _safe_profile_name(name):
        value=re.sub(r"[^A-Za-z0-9ÄÖÜäöüß._ -]+","_",str(name or "")).strip()
        value=value.strip(". ")
        return value[:80]

    def refresh_profiles(self):
        if not hasattr(self,"profile_combo"):
            return
        current=self.profile_combo.currentData()
        self.profile_combo.clear()
        files=sorted(self._profile_dir().glob("*.json"),key=lambda p:p.name.lower())
        if not files:
            self.profile_combo.addItem("Keine gespeicherten Profile",None)
            return
        for p in files:
            self.profile_combo.addItem(p.stem,p)
        if current:
            pos=self.profile_combo.findData(current)
            if pos>=0:
                self.profile_combo.setCurrentIndex(pos)

    def save_profile(self):
        name,ok=QInputDialog.getText(
            self,"Profil speichern","Name des Profils:"
        )
        if not ok:
            return
        name=self._safe_profile_name(name)
        if not name:
            QMessageBox.warning(self,"Profil","Bitte einen gültigen Profilnamen eingeben.")
            return
        self.save_cfg()
        try:
            data=json.loads(CFG_FILE.read_text(encoding="utf-8"))
            target=self._profile_dir() / f"{name}.json"
            target.write_text(
                json.dumps(data,ensure_ascii=False,indent=2),
                encoding="utf-8"
            )
            try:
                target.chmod(0o600)
            except Exception:
                pass
            self.refresh_profiles()
            pos=self.profile_combo.findData(target)
            if pos>=0:
                self.profile_combo.setCurrentIndex(pos)
            self.log(f"Profil gespeichert: {name}")
            QMessageBox.information(
                self,"Profil",
                f"Profil „{name}“ wurde gespeichert.\n\n"
                "Hinweis: Profile können Zugangsdaten enthalten und werden deshalb nur lokal gespeichert."
            )
        except Exception as e:
            self.show_copyable_error("Profil speichern",str(e))

    def load_profile(self):
        path=self.profile_combo.currentData()
        if not path:
            QMessageBox.information(self,"Profil","Bitte zuerst ein gespeichertes Profil auswählen.")
            return
        path=Path(path)
        if QMessageBox.question(
            self,"Profil laden",
            f"Profil „{path.stem}“ laden?\n\n"
            "Die aktuell sichtbaren Einstellungen werden durch die Profilwerte ersetzt.",
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No
        ) != QMessageBox.Yes:
            return
        try:
            data=json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data,dict):
                raise ValueError("Profil enthält keine gültige Konfiguration.")
            ensure_cfg()
            CFG_FILE.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
            try:
                CFG_FILE.chmod(0o600)
            except Exception:
                pass
            self.load_cfg()
            self.refresh_ports()
            self.refresh_audio_devices()
            self.refresh_pc_audio_devices()
            self._apply_operating_mode_ui()
            self._apply_simple_widget_visibility()
            self.update_start_status()
            self.log(f"Profil geladen: {path.stem}")
            QMessageBox.information(self,"Profil",f"Profil „{path.stem}“ wurde geladen.")
        except Exception as e:
            self.show_copyable_error("Profil laden",str(e))

    def delete_profile(self):
        path=self.profile_combo.currentData()
        if not path:
            return
        path=Path(path)
        if QMessageBox.question(
            self,"Profil löschen",
            f"Profil „{path.stem}“ wirklich löschen?",
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No
        ) != QMessageBox.Yes:
            return
        try:
            path.unlink(missing_ok=True)
            self.refresh_profiles()
            self.log(f"Profil gelöscht: {path.stem}")
        except Exception as e:
            self.show_copyable_error("Profil löschen",str(e))

    def export_encrypted_backup(self):
        """Create an encrypted backup without stopping the gateway."""

        from .backup_dialog import BackupExportDialog
        from .backup_export_worker import BackupExportWorker
        from .config_backup import collect_backup_snapshot
        from PySide6.QtCore import QSettings

        if getattr(self, "_backup_export_busy", False):
            return

        if getattr(self, "_shutdown_in_progress", False):
            return

        if getattr(self, "_config_loading", False):
            QMessageBox.warning(
                self,
                "Datensicherung",
                "Die Konfiguration wird momentan geladen."
            )
            return

        standard_target = (
            Path.home() / ".config" / "funkgateway-ui"
        )

        dialog = BackupExportDialog(
            self,
            version=VERSION,
            allow_zello=(CFG_DIR == standard_target),
        )

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        options = dialog.take_options()

        if options is None:
            return

        self._backup_export_busy = True
        self._backup_export_result = None
        self._backup_export_worker = None

        self.encrypted_backup_btn.setEnabled(False)

        self.backup_status_label.setText(
            "Sicherungsbestand wird vorbereitet ..."
        )

        try:
            if (
                options.include_zello
                and CFG_DIR != standard_target
            ):
                raise RuntimeError(
                    "Schlüsselbundexport deaktiviert."
                )

            if getattr(self, "_config_loading", False):
                raise RuntimeError(
                    "Konfiguration wird geladen."
                )

            self.save_cfg()

            if hasattr(self, "mumble_native_panel"):
                settings = self.mumble_native_panel.settings
                settings.sync()

                if settings.status() != QSettings.Status.NoError:
                    raise RuntimeError(
                        "Mumble-Einstellungen nicht gespeichert."
                    )

            snapshot = collect_backup_snapshot(
                CFG_DIR,
                include_assets=True,
                include_zello=options.include_zello,
            )

            worker = BackupExportWorker(
                CFG_DIR,
                options,
                VERSION,
                parent=self,
                snapshot=snapshot,
            )

            self._backup_export_worker = worker

            worker.phase_changed.connect(
                self._backup_export_phase
            )
            worker.succeeded.connect(
                self._backup_export_succeeded
            )
            worker.failed.connect(
                self._backup_export_failed
            )
            worker.finished.connect(
                self._backup_export_finished
            )

            worker.start()

        except Exception:
            self._backup_export_result = (
                False,
                "Der Sicherungsbestand konnte nicht "
                "sicher vorbereitet werden."
            )

            self._backup_export_finished()

    def _backup_export_phase(self, phase):
        self.backup_status_label.setText(phase)

    def _backup_export_succeeded(self, report):
        self._backup_export_result = (True, report)

    def _backup_export_failed(self, message):
        self._backup_export_result = (False, message)

    def _backup_export_finished(self):
        """Release worker resources only after its completion."""

        from .backup_messages import format_backup_report

        worker = getattr(
            self, "_backup_export_worker", None
        )

        if worker is not None and worker.isRunning():
            return

        self._backup_export_worker = None
        self._backup_export_busy = False

        self.encrypted_backup_btn.setEnabled(True)

        if worker is not None:
            worker.deleteLater()

        result = getattr(
            self, "_backup_export_result", None
        )

        self._backup_export_result = None

        if result is None:
            result = (
                False,
                "Die Datensicherung wurde nicht bestätigt."
            )

        success, value = result

        dialog = QMessageBox(self)
        dialog.setWindowTitle("FunkGateway-Datensicherung")
        dialog.setTextFormat(Qt.TextFormat.PlainText)

        if success:
            warnings = value.get("warnings", [])

            self.backup_status_label.setText(
                "Sicherung erstellt – Hinweise vorhanden."
                if warnings
                else "Sicherung erfolgreich erstellt."
            )

            dialog.setIcon(
                QMessageBox.Icon.Warning
                if warnings
                else QMessageBox.Icon.Information
            )

            dialog.setText(format_backup_report(value))

            self.log(
                "Verschlüsselte Datensicherung erstellt."
            )

        else:
            self.backup_status_label.setText(
                "Datensicherung fehlgeschlagen."
            )

            dialog.setIcon(QMessageBox.Icon.Critical)
            dialog.setText(str(value))

            self.log(
                "Verschlüsselte Datensicherung fehlgeschlagen."
            )

        dialog.setStandardButtons(
            QMessageBox.StandardButton.Ok
        )

        dialog.exec()


    def export_config_backup(self):
        self.save_cfg()
        suggested=str(Path.home()/f"FunkGateway-Konfiguration-{VERSION}.json")
        target,_=QFileDialog.getSaveFileName(
            self,"FunkGateway-Konfiguration sichern",suggested,
            "JSON-Datei (*.json)"
        )
        if not target:
            return
        try:
            data=json.loads(CFG_FILE.read_text(encoding="utf-8"))
            wrapper={
                "funkgateway_backup_version":1,
                "application_version":VERSION,
                "created_at":datetime.now().isoformat(timespec="seconds"),
                "config":data,
            }
            Path(target).write_text(
                json.dumps(wrapper,ensure_ascii=False,indent=2),encoding="utf-8"
            )
            try:
                Path(target).chmod(0o600)
            except Exception:
                pass
            self.log(f"Konfigurationssicherung erstellt: {target}")
            QMessageBox.information(
                self,"Konfiguration sichern",
                "Sicherung erstellt.\n\n"
                "Achtung: Die Sicherung kann Zugangsdaten und Authentifizierungsdaten enthalten. "
                "Bitte wie ein Passwort behandeln."
            )
        except Exception as e:
            self.show_copyable_error("Konfiguration sichern",str(e))

    def import_config_backup(self):
        source,_=QFileDialog.getOpenFileName(
            self,"FunkGateway-Konfiguration wiederherstellen","",
            "JSON-Datei (*.json);;Alle Dateien (*)"
        )
        if not source:
            return
        try:
            raw=json.loads(Path(source).read_text(encoding="utf-8"))
            data=raw.get("config") if isinstance(raw,dict) and "config" in raw else raw
            if not isinstance(data,dict):
                raise ValueError("Die gewählte Datei enthält keine gültige FunkGateway-Konfiguration.")
            if QMessageBox.question(
                self,"Konfiguration wiederherstellen",
                "Die aktuelle Konfiguration wird ersetzt. Vorher wird automatisch eine Sicherung "
                "der jetzigen config.json angelegt.\n\nFortfahren?",
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No
            ) != QMessageBox.Yes:
                return

            ensure_cfg()
            if CFG_FILE.exists():
                stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
                shutil.copy2(CFG_FILE,CFG_DIR/f"config-before-restore-{stamp}.json")
            CFG_FILE.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
            try:
                CFG_FILE.chmod(0o600)
            except Exception:
                pass
            self.load_cfg()
            self.refresh_ports()
            self.refresh_audio_devices()
            self.refresh_pc_audio_devices()
            self._apply_operating_mode_ui()
            self._apply_simple_widget_visibility()
            self.update_start_status()
            self.log(f"Konfiguration wiederhergestellt aus: {source}")
            QMessageBox.information(
                self,"Konfiguration wiederherstellen",
                "Konfiguration wurde geladen. Für vollständig neu initialisierte Audio-/PTT-Komponenten "
                "ist ein Neustart von FunkGateway empfehlenswert."
            )
        except Exception as e:
            self.show_copyable_error("Konfiguration wiederherstellen",str(e))

    @staticmethod
    def _redact_config_data(data):
        secret_tokens=(
            "secret","password","passwd","token","api_key","apikey",
            "pin_hash","pin_salt","totp","write_secret","read_secret"
        )
        def walk(value,key=""):
            if isinstance(value,dict):
                out={}
                for k,v in value.items():
                    low=str(k).lower()
                    if any(tok in low for tok in secret_tokens):
                        out[k]="[REDACTED]" if v not in ("",None,False) else v
                    else:
                        out[k]=walk(v,k)
                return out
            if isinstance(value,list):
                return [walk(v,key) for v in value]
            return value
        return walk(data)

    def _redact_log_text(self,text,config):
        result=str(text)
        secret_tokens=(
            "secret","password","passwd","token","api_key","apikey",
            "pin_hash","pin_salt","totp","write_secret","read_secret"
        )
        values=[]
        def collect(value,key=""):
            if isinstance(value,dict):
                for k,v in value.items():
                    low=str(k).lower()
                    if any(tok in low for tok in secret_tokens) and isinstance(v,str) and len(v)>=3:
                        values.append(v)
                    else:
                        collect(v,k)
            elif isinstance(value,list):
                for v in value:
                    collect(v,key)
        collect(config)
        for value in sorted(set(values),key=len,reverse=True):
            result=result.replace(value,"[REDACTED]")
        return result

    def create_diagnostic_bundle(self):
        self.save_cfg()
        suggested=str(Path.home()/f"FunkGateway-Diagnose-{VERSION}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip")
        target,_=QFileDialog.getSaveFileName(
            self,"Diagnosepaket erstellen",suggested,"ZIP-Datei (*.zip)"
        )
        if not target:
            return
        try:
            config={}
            if CFG_FILE.exists():
                config=json.loads(CFG_FILE.read_text(encoding="utf-8"))
            redacted=self._redact_config_data(config)

            checks=self.run_self_test(show_dialog=False)
            lines=[
                f"FunkGateway UI {VERSION}",
                f"Zeit: {datetime.now().isoformat(timespec='seconds')}",
                f"System: {platform.platform()}",
                f"Python: {platform.python_version()}",
                "",
                "Selbsttest:",
            ]
            for state,label,detail in checks:
                lines.append(f"{state} {label}: {detail}")

            commands={
                "pactl-info.txt":["pactl","info"],
                "audio-sources.txt":["pactl","list","short","sources"],
                "audio-sinks.txt":["pactl","list","short","sinks"],
                "serial-devices.txt":["bash","-lc","ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true"],
                "usb-devices.txt":["bash","-lc","command -v lsusb >/dev/null && lsusb || true"],
            }

            with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED) as z:
                z.writestr("diagnostic-summary.txt","\n".join(lines)+"\n")
                z.writestr(
                    "config-redacted.json",
                    json.dumps(redacted,ensure_ascii=False,indent=2)
                )
                for name,cmd in commands.items():
                    try:
                        r=subprocess.run(cmd,capture_output=True,text=True,timeout=8,check=False)
                        content=(r.stdout or "") + (("\nSTDERR:\n"+r.stderr) if r.stderr else "")
                    except Exception as e:
                        content=f"Fehler beim Abruf: {e}\n"
                    z.writestr(name,content)
                if LOG_FILE.exists():
                    logtxt=LOG_FILE.read_text(encoding="utf-8",errors="replace")
                    z.writestr("gateway-log-redacted.txt",self._redact_log_text(logtxt,config))

            self.log(f"Diagnosepaket erstellt: {target}")
            QMessageBox.information(
                self,"Diagnosepaket",
                "Diagnosepaket erstellt. Bekannte Zugangsdaten und Authentifizierungsgeheimnisse "
                "wurden aus Konfiguration und Log entfernt."
            )
        except Exception as e:
            self.show_copyable_error("Diagnosepaket erstellen",str(e))

    def _self_test_ptt(self):
        method=self.ptt_method.currentText().lower()
        if "test" in method or "trocken" in method or "dry" in method:
            return True,"Testmodus – keine Hardware erforderlich"
        if "seri" in method or "rts" in method or "dtr" in method:
            port=self.selected_port()
            if port and Path(port).exists():
                return True,f"Serielle Schnittstelle vorhanden: {port}"
            return False,f"Serielle Schnittstelle nicht verfügbar: {port or 'nicht gewählt'}"
        if "cm108" in method or "cm119" in method:
            dev=self.cm_dev.text().strip()
            return (bool(dev),f"CM108/CM119-Gerät: {dev or 'nicht gewählt'}")
        if "gpio" in method:
            chip=self.gpio_chip.text().strip()
            return (bool(chip),f"GPIO: {chip or 'nicht gewählt'}, Line {self.gpio_line.value()}")
        return True,f"PTT-Methode konfiguriert: {self.ptt_method.currentText()}"

    def run_self_test(self, show_dialog=True):
        results=[]

        def add(ok,label,detail):
            results.append(("OK" if ok else "FEHLER",label,str(detail)))

        # Config/write test
        try:
            ensure_cfg()
            probe=CFG_DIR/".write-test"
            probe.write_text("ok",encoding="utf-8")
            probe.unlink(missing_ok=True)
            if CFG_FILE.exists():
                json.loads(CFG_FILE.read_text(encoding="utf-8"))
            add(True,"Konfiguration","Verzeichnis beschreibbar, JSON lesbar")
        except Exception as e:
            add(False,"Konfiguration",e)

        # Required desktop audio tools
        tools=[x for x in ("pactl","parec","paplay") if shutil.which(x)]
        add(len(tools)==3,"Audio-Werkzeuge",
            "pactl/parec/paplay vorhanden" if len(tools)==3 else
            "Fehlt: "+", ".join(x for x in ("pactl","parec","paplay") if not shutil.which(x)))

        # Current audio devices. PC mode intentionally skips all HF/PTT checks.
        if self._is_pc_mode():
            try:
                sinks=subprocess.check_output(["pactl","list","short","sinks"],text=True,stderr=subprocess.DEVNULL)
                sink=self.pc_parrot_output.currentData()
                add(bool(sink and str(sink) in sinks),"PC-Audio-Ausgang",sink or "kein Ausgang gewählt")
            except Exception as e:
                add(False,"PC-Audio-Ausgang",e)
            try:
                sources=subprocess.check_output(["pactl","list","short","sources"],text=True,stderr=subprocess.DEVNULL)
                source=self.pc_parrot_input.currentData()
                add(bool(source and str(source) in sources),"PC-Audio-Eingang",source or "kein Eingang gewählt")
            except Exception as e:
                add(False,"PC-Audio-Eingang",e)
            add(True,"Funkhardware / PTT","Im PC-/TeamSpeak-Modus nicht erforderlich")
        else:
            try:
                sinks=subprocess.check_output(["pactl","list","short","sinks"],text=True,stderr=subprocess.DEVNULL)
                sink=self.target_sink.currentData()
                add(bool(sink and str(sink) in sinks),"Funk-Ausgang",sink or "kein Ausgang gewählt")
            except Exception as e:
                add(False,"Funk-Ausgang",e)
            try:
                sources=subprocess.check_output(["pactl","list","short","sources"],text=True,stderr=subprocess.DEVNULL)
                source=self.rx_source.currentData()
                add(bool(source and str(source) in sources),"Funk-RX",source or "keine RX-Quelle gewählt")
            except Exception as e:
                add(False,"Funk-RX",e)
            ok,detail=self._self_test_ptt()
            add(ok,"PTT-Konfiguration",detail)

        # Optional integrations.
        if self.ts_enabled.isChecked():
            try:
                self._configure_teamspeak()
                info=self.ts_client.test()
                add(True,"TeamSpeak",info)
            except Exception as e:
                add(False,"TeamSpeak",e)
        else:
            add(True,"TeamSpeak","Modul ausgeschaltet")

        if self._is_pc_mode():
            add(True,"Mumble","Im PC-/TeamSpeak-Modus nicht erforderlich")
        elif self.mumble_enabled.isChecked():
            try:
                status=self.mumble_local.status()
                add(bool(status.get("running")),"Mumble",self._mumble_local_status_text(status))
            except Exception as e:
                add(False,"Mumble",e)
        else:
            add(True,"Mumble","Modul ausgeschaltet")

        self._last_self_test=results
        self.update_start_status(results)

        if show_dialog:
            ok_count=sum(1 for state,_,_ in results if state=="OK")
            text="\n".join(
                f"{'✓' if state=='OK' else '✗'} {label}: {detail}"
                for state,label,detail in results
            )
            QMessageBox.information(
                self,"FunkGateway Selbsttest",
                f"{ok_count}/{len(results)} Prüfungen ohne Fehler.\n\n{text}"
            )
            self.log(f"Selbsttest abgeschlossen: {ok_count}/{len(results)} OK.")
        return results

    def update_start_status(self, results=None):
        if not hasattr(self,"status_audio"):
            return
        if results is None:
            results=getattr(self,"_last_self_test",None)

        mode=self._mode()
        if mode=="pc":
            source=self.pc_parrot_input.currentData() if hasattr(self,"pc_parrot_input") else None
            sink=self.pc_parrot_output.currentData() if hasattr(self,"pc_parrot_output") else None
            active_port=self._active_source_hardware_port(source) if source else ""
            mic_proc=getattr(self,"pc_mic_monitor_proc",None)
            if source and (mic_proc is None or mic_proc.poll() is not None
                           or getattr(self,"pc_mic_monitor_source",None)!=source):
                self._start_pc_mic_monitor()
            self.status_audio.setText(
                ("bereit" + (f" – Port {active_port}" if active_port else ""))
                if source and sink else "PC-Ein-/Ausgabe noch nicht vollständig gewählt"
            )
            self.status_ptt.setText("nicht verwendet")
        elif mode=="voip_parrot":
            self.status_audio.setText("virtuelle VoIP-Papagei-Wege bereit")
            self.status_ptt.setText("nicht verwendet")
        else:
            sink=self.target_sink.currentData() if hasattr(self,"target_sink") else None
            source=self.rx_source.currentData() if hasattr(self,"rx_source") else None
            self.status_audio.setText(
                "bereit" if sink and source else "Ausgang oder RX-Quelle noch nicht vollständig gewählt"
            )
            ptt=self.ptt_method.currentText() if hasattr(self,"ptt_method") else "—"
            self.status_ptt.setText(
                ("aktiv – " if self.tx else "bereit – ") + ptt
            )

        # Live-Status der VoIP-Integrationen verwenden. Ein aktiviertes Modul
        # bedeutet nicht automatisch, dass der jeweilige Client verbunden ist.
        parts=[]
        voip_connected=False
        if hasattr(self,"ts_enabled") and self.ts_enabled.isChecked():
            ts_state=getattr(self,"ts_last_status",None)
            if ts_state == "connected":
                parts.append("TeamSpeak aktiv")
                voip_connected=True
            elif ts_state is None:
                parts.append("TeamSpeak prüft …")
            else:
                parts.append("TeamSpeak getrennt")
        native_panel=getattr(self,"mumble_native_panel",None)
        native_mumble_connected=bool(
            native_panel is not None and native_panel.client.connected
        )
        if native_mumble_connected:
            # The built-in client is independent of the external desktop
            # client checkbox/status and takes precedence in the dashboard.
            parts.append("Mumble intern aktiv")
            voip_connected=True
        elif hasattr(self,"mumble_enabled") and self.mumble_enabled.isChecked():
            mumble_state=str(getattr(self,"mumble_last_status","") or "")
            if "Mumble verbunden" in mumble_state:
                parts.append("Mumble extern aktiv")
                voip_connected=True
            elif "Status unklar" in mumble_state or "nicht lesbar" in mumble_state:
                parts.append("Mumble extern: Status unklar")
            elif not mumble_state:
                parts.append("Mumble extern prüft …")
            else:
                parts.append("Mumble extern getrennt")
        elif native_panel is not None:
            parts.append("Mumble getrennt")
        if hasattr(self,"frn_panel"):
            parts.append("FRN aktiv" if self.frn_panel.connected else "FRN Alpha getrennt")
            if self.frn_panel.connected: voip_connected=True
        if hasattr(self, "zello_panel"):
            parts.append("Zello aktiv" if self.zello_panel.connected else "Zello getrennt")
            if self.zello_panel.connected:
                voip_connected = True
        if not parts:
            parts.append("keine optionale Integration aktiv")
        self.status_voip.setText(", ".join(parts))

        self.status_config.setText(
            "gespeichert" if CFG_FILE.exists() else "noch keine config.json gespeichert"
        )

        if results:
            failures=[label for state,label,_ in results if state!="OK"]
            if failures:
                self.status_config.setText(
                    "Selbsttest mit Hinweis/Fehler: " + ", ".join(failures)
                )

        # 0.6.0 Dashboard: Inhalt UND Farbe folgen der Betriebsart.
        if hasattr(self,"card_rx"):
            rx_active=bool(getattr(self,"rx_was_active",False))
            tx_active=bool(getattr(self,"tx",False))
            voip_ok=bool(voip_connected)

            if mode=="pc":
                mic_ready=bool(source)
                mic_active=bool(getattr(self,"pc_mic_active",False) or getattr(self,"ts_self_talking",False))
                mic_proc=getattr(self,"pc_mic_monitor_proc",None)
                mic_live=bool(mic_proc is not None and mic_proc.poll() is None)
                pc_audio_ready=bool(source and sink)
                mic_text="SPRICHT" if mic_active else ("RUHE" if mic_live else ("BEREIT" if mic_ready else "NICHT GEWÄHLT"))
                self.card_rx.setText("Mikrofon\n" + mic_text)
                self.card_tx.setText("PC-Audio\n" + ("BEREIT" if pc_audio_ready else "PRÜFEN"))
                self.card_voip.setText("VoIP\n" + " / ".join(parts))
                hw=active_port or "—"
                self.card_hw.setText("Audio-Port\n" + self._pretty_hw_port(hw))
                states=("active" if mic_active else "normal","normal","normal" if voip_ok else "warn","normal" if hw!="—" else "warn")

            elif mode=="radio_parrot":
                recording=bool(getattr(self,"parrot_recording",False))
                buffering=bool(getattr(self,"parrot_guard_buffering",False))
                playing=bool(getattr(self,"parrot_playing",False))
                beacon_running=bool(getattr(self,"parrot_beacon_in_progress",False))
                beacon_pending=bool(getattr(self,"parrot_pending_beacon",False))
                self.card_rx.setText("Funk-RX\n" + ("AKTIV" if rx_active else "WARTET"))
                rec_text="LÄUFT" if recording else ("PUFFERT" if buffering else "BEREIT")
                self.card_tx.setText("Aufnahme\n" + rec_text)
                self.card_voip.setText("Wiedergabe\n" + ("LÄUFT" if playing else "AUS"))
                bake_text="LÄUFT" if beacon_running else ("FÄLLIG" if beacon_pending else "BEREIT")
                self.card_hw.setText("Papageibake\n" + bake_text)
                states=("normal","normal","normal","warn" if beacon_pending and not beacon_running else "normal")

            elif mode=="voip_parrot":
                running=bool(getattr(self,"voip_parrot_running",False))
                phase=str(getattr(self,"voip_parrot_phase","idle") or "idle")
                phase_rx={"listen":"LAUSCHT","record":"EMPFANG","delay":"WARTET","playback":"RÜCKGABE"}.get(phase,"BEREIT")
                self.card_rx.setText("VoIP-RX\n" + (phase_rx if running else "BEREIT"))
                self.card_tx.setText("Aufnahme\n" + ("LÄUFT" if phase=="record" else ("BEREIT" if running else "AUS")))
                self.card_voip.setText("Wiedergabe\n" + ("LÄUFT" if phase=="playback" else ("WARTET" if phase=="delay" else "AUS")))
                auto_route=bool(hasattr(self,"voip_parrot_auto_route") and self.voip_parrot_auto_route.isChecked())
                self.card_hw.setText("Auto-Routing\n" + ("AKTIV" if auto_route else "AUS"))
                states=("normal","normal","normal","normal" if auto_route else "warn")

            else:  # Funk-Gateway
                self.card_rx.setText("RX\n" + ("AKTIV" if rx_active else "FREI"))
                self.card_tx.setText("TX / PTT\n" + ("SENDEN" if tx_active else "AUS"))
                self.card_voip.setText("VoIP\n" + " / ".join(parts))
                hw=self._active_source_hardware_port(source) if source else "—"
                self.card_hw.setText("Audio-Port\n" + self._pretty_hw_port(hw))
                states=("normal","normal","normal" if voip_ok else "warn","normal" if hw and hw!="—" else "warn")

            # Betriebsart selbst ist eine normale, farblich passende Modulkachel.
            mode_label={
                "pc":"PC-USER\nAKTIV",
                "gateway":"FUNK-GATEWAY\nAKTIV" if bool(self.bridge) else "FUNK-GATEWAY\nBEREIT",
                "radio_parrot":"FUNK-PAPAGEI\n" + ("AKTIV" if self.parrot_enabled.isChecked() else "BEREIT"),
                "voip_parrot":"VOIP-PAPAGEI\n" + ("AKTIV" if getattr(self,"voip_parrot_running",False) else "BEREIT"),
            }.get(mode,"BETRIEBSART")
            self.card_mode.setText(mode_label)
            self.card_mode.setStyleSheet(self._dashboard_card_style(mode,"active"))
            for card,state in zip((self.card_rx,self.card_tx,self.card_voip,self.card_hw),states):
                card.setStyleSheet(self._dashboard_card_style(mode,state))

            # Analoges S-Meter mit echten vorhandenen Livepegeln.
            if hasattr(self,"s_meter"):
                if mode=="pc":
                    meter_db=float(getattr(self,"pc_mic_dbfs",-120.0))
                    meter_caption="Mikrofonpegel"
                elif mode=="voip_parrot":
                    meter_db=float(getattr(self,"voip_parrot_dbfs",-120.0))
                    meter_caption="VoIP-RX-Pegel"
                else:
                    meter_db=float(getattr(self,"rx_last_db",-120.0))
                    meter_caption="Funk-RX-Pegel"
                self.s_meter.setAccent(MODE_COLORS.get(mode,"#2F80ED"))
                self.s_meter.setCaption(meter_caption)
                self.s_meter.setLevel(meter_db)

        # Globale Live-Statusleiste: ebenfalls nur modusspezifisch relevante
        # Zustände anzeigen. So sieht PC-User nicht mehr nach Funk-Gateway aus.
        if hasattr(self,"live_status_bar"):
            mode_name=self._mode_title(mode)
            guard="Bake-Schutz aktiv" if bool(getattr(self,"rf_exclusive_active",False)) else "Bake-Schutz bereit"
            guard_color="#F2994A" if bool(getattr(self,"rf_exclusive_active",False)) else "#2F80ED"
            mode_color=MODE_COLORS.get(mode,"#2F80ED")

            if mode=="pc":
                mic_ready=bool(source)
                mic_active=bool(getattr(self,"pc_mic_active",False) or getattr(self,"ts_self_talking",False))
                mic_proc=getattr(self,"pc_mic_monitor_proc",None)
                mic_live=bool(mic_proc is not None and mic_proc.poll() is None)
                audio_ready=bool(source and sink)
                hw_label=self._pretty_hw_port(active_port or "—")
                voip_short=", ".join(parts)
                mic_status="Mikrofon spricht" if mic_active else ("Mikrofon Ruhe" if mic_live else ("Mikrofon bereit" if mic_ready else "Mikrofon prüfen"))
                chunks=(
                    ("#27AE60" if mic_active else mode_color,mic_status),
                    (mode_color,"PC-Audio bereit" if audio_ready else "PC-Audio prüfen"),
                    ("#2E9D57" if voip_ok else "#7F8C8D",voip_short),
                    (mode_color,hw_label),
                    (guard_color,guard),
                )
            elif mode=="radio_parrot":
                recording=bool(getattr(self,"parrot_recording",False))
                buffering=bool(getattr(self,"parrot_guard_buffering",False))
                playing=bool(getattr(self,"parrot_playing",False))
                beacon_running=bool(getattr(self,"parrot_beacon_in_progress",False))
                beacon_pending=bool(getattr(self,"parrot_pending_beacon",False))
                chunks=(
                    (mode_color,"Funk-RX aktiv" if bool(getattr(self,"rx_was_active",False)) else "Funk-RX wartet"),
                    (mode_color,"Aufnahme läuft" if recording else ("Aufnahme puffert" if buffering else "Aufnahme bereit")),
                    (mode_color,"Wiedergabe läuft" if playing else "Wiedergabe aus"),
                    ("#F2994A" if beacon_pending else mode_color,"Papageibake läuft" if beacon_running else ("Papageibake fällig" if beacon_pending else "Papageibake bereit")),
                    (guard_color,guard),
                )
            elif mode=="voip_parrot":
                running=bool(getattr(self,"voip_parrot_running",False))
                phase=str(getattr(self,"voip_parrot_phase","idle") or "idle")
                auto_route=bool(hasattr(self,"voip_parrot_auto_route") and self.voip_parrot_auto_route.isChecked())
                rx_text={"listen":"VoIP-RX lauscht","record":"VoIP-RX empfängt","delay":"Rückgabe wartet","playback":"VoIP-Rückgabe"}.get(phase,"VoIP-RX bereit")
                chunks=(
                    (mode_color,rx_text if running else "VoIP-Papagei bereit"),
                    (mode_color,"Aufnahme läuft" if phase=="record" else "Aufnahme bereit"),
                    (mode_color,"Wiedergabe läuft" if phase=="playback" else "Wiedergabe aus"),
                    (mode_color if auto_route else "#7F8C8D","Auto-Routing aktiv" if auto_route else "Auto-Routing aus"),
                )
            else:
                rx_active=bool(getattr(self,"rx_was_active",False))
                tx_active=bool(getattr(self,"tx",False))
                rx_text="RX AKTIV" if rx_active else "RX frei"
                tx_text="TX SENDEN" if tx_active else "TX aus"
                voip_short=", ".join(parts)
                try:
                    hw_short=(self._active_source_hardware_port(source) if source else "") or "Audio-Port —"
                except Exception:
                    hw_short="Audio-Port —"
                hw_label=self._pretty_hw_port(hw_short) if hw_short!="Audio-Port —" else hw_short
                chunks=(
                    ("#27AE60" if rx_active else mode_color,rx_text),
                    ("#E53935" if tx_active else "#7F8C8D",tx_text),
                    ("#2E9D57" if voip_ok else "#7F8C8D",voip_short),
                    (mode_color,hw_label),
                    (guard_color,guard),
                )

            detail="&nbsp;&nbsp;".join(
                f"<span style='color:{color}'>●</span> {html.escape(str(label))}"
                for color,label in chunks
            )
            if hasattr(self,"frn_panel"):
                frn=self.frn_panel
                frn_color="#27AE60" if frn.connected else "#7F8C8D"
                frn_label=(f"FRN {frn.room.text().strip() or 'verbunden'}" if frn.connected else "FRN getrennt")
                if frn.talker_name: frn_label += f" · RX {frn.talker_name}"
                if frn.ptt_active: frn_label += " · TX"
                detail += f"&nbsp;&nbsp;<span style='color:{frn_color}'>●</span> {html.escape(frn_label)}"
            if native_mumble_connected:
                speaker_names=getattr(self,"_native_mumble_speakers",[])
                native_label="Mumble intern verbunden"
                channel=native_panel.current_channel.text().strip()
                if channel and channel!="—":
                    native_label+=" · "+channel
                if speaker_names:
                    native_label+=" · Sprecher: "+", ".join(speaker_names[:3])
                    if len(speaker_names)>3:
                        native_label+=f" (+{len(speaker_names)-3})"
                else:
                    native_label+=" · RX frei"
                detail+=(
                    "&nbsp;&nbsp;<span style='color:#27AE60'>●</span> "+
                    html.escape(native_label)
                )
            if hasattr(self,"zello_panel") and self.zello_panel.connected:
                zp=self.zello_panel
                label="Zello · "+(zp.channel.text().strip() or "Kanal")
                if zp.talker_name:
                    label+=" · RX "+zp.talker_name
                elif getattr(zp,"_tx_wanted",False):
                    label+=" · TX"
                else:
                    label+=" · RX frei"
                detail+="&nbsp;&nbsp;<span style='color:#27AE60'>●</span> "+html.escape(label)
            self.live_status_bar.setText(f"<b>{html.escape(mode_name)}</b>&nbsp;&nbsp;{detail}")

    @staticmethod
    def _wizard_copy_combo(src, dst):
        """Copy visible entries/data and selection from one combo box to another."""
        dst.clear()
        for i in range(src.count()):
            dst.addItem(src.itemText(i),src.itemData(i))
        if src.currentIndex() >= 0 and src.currentIndex() < dst.count():
            dst.setCurrentIndex(src.currentIndex())

    @staticmethod
    def _wizard_set_combo_from(src, dst):
        data=src.currentData()
        idx=dst.findData(data)
        if idx < 0:
            idx=dst.findText(src.currentText())
        if idx >= 0:
            dst.setCurrentIndex(idx)
        elif dst.isEditable() and src.currentText().strip():
            dst.setCurrentText(src.currentText().strip())

    def run_setup_assistant(self):
        """Start the setup wizard matching the currently selected operating mode."""
        mode=self._mode()
        if mode=="pc":
            return self._run_pc_setup_assistant()
        if mode=="voip_parrot":
            return self._run_voip_parrot_setup_assistant()
        if mode=="radio_parrot":
            return self._run_radio_parrot_setup_assistant()
        return self._run_gateway_setup_assistant()

    def _run_first_start_wizard(self):
        """Ask for the primary operating role on a completely fresh installation."""
        if CFG_FILE.exists():
            return
        wiz=self._new_setup_wizard("FunkGateway – Erster Start")
        p=QWizardPage(); p.setTitle("Betriebsart auswählen")
        p.setSubTitle("Wie soll FunkGateway auf diesem Rechner hauptsächlich verwendet werden?")
        f=QFormLayout(p)
        choice=QComboBox()
        choice.addItem("PC-User – normaler PC-/TeamSpeak-Betrieb","pc")
        choice.addItem("Funk-Gateway – Funk und VoIP verbinden","gateway")
        choice.addItem("Funk-Papagei – Funkdurchgänge aufnehmen und zurücksenden","radio_parrot")
        choice.addItem("VoIP-Papagei – TeamSpeak/Mumble/TeamTalk als Papagei","voip_parrot")
        f.addRow("Betriebsart:",choice)
        note=QLabel("Die Auswahl bleibt später oben im Hauptfenster jederzeit umschaltbar. Jede Betriebsart behält ihre eigenen Einstellungen.")
        note.setWordWrap(True); f.addRow("",note)
        wiz.addPage(p)
        p2=QWizardPage(); p2.setTitle("Weiter mit der Einrichtung")
        l=QVBoxLayout(p2); n=QLabel("Nach dem Speichern startet automatisch der passende Einrichtungsassistent für die gewählte Betriebsart.")
        n.setWordWrap(True); l.addWidget(n); l.addStretch(1); wiz.addPage(p2)
        if wiz.exec()!=QWizard.Accepted:
            return
        mode=choice.currentData() or "pc"
        idx=self.operating_mode.findData(mode)
        if idx>=0: self.operating_mode.setCurrentIndex(idx)
        self.save_cfg()
        QTimer.singleShot(0,self.run_setup_assistant)

    def _run_voip_parrot_setup_assistant(self):
        wiz=self._new_setup_wizard("FunkGateway – VoIP-Papagei-Einrichtung")
        p=QWizardPage(); p.setTitle("Willkommen")
        l=QVBoxLayout(p); n=QLabel("Dieser Assistent richtet FunkGateway als plattformunabhängigen VoIP-Papagei ein. Im VoIP-Client bleiben Wiedergabe und Mikrofon auf Standard/Default. FunkGateway routet die laufenden Streams automatisch auf die benötigten virtuellen Geräte und beim Moduswechsel wieder zurück.")
        n.setWordWrap(True); l.addWidget(n); l.addStretch(1); wiz.addPage(p)
        p=QWizardPage(); p.setTitle("Papagei")
        f=QFormLayout(p)
        maxs=QSpinBox(); maxs.setRange(1,300); maxs.setValue(self.voip_parrot_max_seconds.value()); maxs.setSuffix(" s")
        pre=QSpinBox(); pre.setRange(0,5000); pre.setValue(self.voip_parrot_prebuffer_ms.value()); pre.setSuffix(" ms")
        cc=QCheckBox("Channel Commander während der Rückgabe setzen"); cc.setChecked(self.voip_parrot_commander.isChecked())
        f.addRow("Maximale Sprechzeit:",maxs); f.addRow("Vorlaufpuffer:",pre); f.addRow("",cc); wiz.addPage(p)
        p=QWizardPage(); p.setTitle("Fertig")
        l=QVBoxLayout(p); n=QLabel("Nach Fertig kann der VoIP-Papagei im eigenen Reiter gestartet werden."); n.setWordWrap(True); l.addWidget(n); wiz.addPage(p)
        if wiz.exec()!=QWizard.Accepted: return
        self.voip_parrot_max_seconds.setValue(maxs.value()); self.voip_parrot_prebuffer_ms.setValue(pre.value()); self.voip_parrot_commander.setChecked(cc.isChecked())
        self.save_cfg(); self._apply_operating_mode_ui()

    def _run_radio_parrot_setup_assistant(self):
        wiz=self._new_setup_wizard("FunkGateway – Funk-Papagei-Einrichtung")
        p=QWizardPage(); p.setTitle("Willkommen")
        l=QVBoxLayout(p); n=QLabel("Dieser Assistent richtet FunkGateway speziell als Funk-Papagei ein."); n.setWordWrap(True); l.addWidget(n); l.addStretch(1); wiz.addPage(p)
        p=QWizardPage(); p.setTitle("Papagei")
        f=QFormLayout(p)
        maxs=QSpinBox(); maxs.setRange(1,180); maxs.setValue(self.parrot_max_seconds.value()); maxs.setSuffix(" s")
        pre=QSpinBox(); pre.setRange(0,5000); pre.setValue(self.parrot_rx_prebuffer_ms.value()); pre.setSuffix(" ms")
        cc=QCheckBox("Channel Commander während der Funk-Papagei-Wiedergabe setzen"); cc.setChecked(self.parrot_channel_commander.isChecked())
        f.addRow("Maximale Sprechzeit:",maxs); f.addRow("Vorlaufpuffer:",pre); f.addRow("",cc); wiz.addPage(p)
        p=QWizardPage(); p.setTitle("Fertig")
        l=QVBoxLayout(p); n=QLabel("Audio/PTT/RX können anschließend bei Bedarf im Reiter Einrichtung nachkonfiguriert werden."); n.setWordWrap(True); l.addWidget(n); wiz.addPage(p)
        if wiz.exec()!=QWizard.Accepted: return
        self.parrot_max_seconds.setValue(maxs.value()); self.parrot_rx_prebuffer_ms.setValue(pre.value()); self.parrot_channel_commander.setChecked(cc.isChecked()); self.parrot_enabled.setChecked(True)
        self.save_cfg(); self._apply_operating_mode_ui()

    def _new_setup_wizard(self, title):
        wiz=QWizard(self)
        wiz.setWindowTitle(title)
        wiz.setWizardStyle(QWizard.ModernStyle)
        wiz.setOption(QWizard.NoBackButtonOnStartPage,True)
        wiz.setButtonText(QWizard.BackButton,"< Zurück")
        wiz.setButtonText(QWizard.NextButton,"Weiter >")
        wiz.setButtonText(QWizard.FinishButton,"Speichern && Fertig")
        wiz.setButtonText(QWizard.CancelButton,"Abbrechen")
        return wiz

    def _run_pc_setup_assistant(self):
        """PC/TeamSpeak wizard: Welcome -> Audio -> TeamSpeak -> Parrot -> CC -> Test -> Finish."""
        try:
            self.refresh_pc_audio_devices()
        except Exception as e:
            self.log(f"PC-Einrichtungsassistent: Audiogerätesuche mit Hinweis: {e}")

        wiz=self._new_setup_wizard("FunkGateway – PC-/TeamSpeak-Einrichtung")

        p=QWizardPage(); p.setTitle("Willkommen")
        l=QVBoxLayout(p)
        intro=QLabel(
            "Dieser Assistent richtet den PC-/TeamSpeak-Modus ein. Funkhardware, PTT, RX-Erkennung "
            "und Rufzeichen werden bewusst nicht abgefragt. Betriebsart: PC / TeamSpeak."
        ); intro.setWordWrap(True); l.addWidget(intro); l.addStretch(1); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Audio")
        p.setSubTitle("Mikrofon und Wiedergabe für den PC-Papagei auswählen.")
        f=QFormLayout(p)
        wiz.pc_input=QComboBox(); self._wizard_copy_combo(self.pc_parrot_input,wiz.pc_input)
        wiz.pc_output=QComboBox(); self._wizard_copy_combo(self.pc_parrot_output,wiz.pc_output)
        f.addRow("Audio-Eingang:",wiz.pc_input); f.addRow("Audio-Ausgang:",wiz.pc_output)
        note=QLabel("Es werden PulseAudio/PipeWire-Geräte verwendet, damit TeamSpeak und FunkGateway das Desktop-Audio gemeinsam nutzen können.")
        note.setWordWrap(True); f.addRow("",note); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("TeamSpeak")
        p.setSubTitle("ClientQuery-Verbindung des lokalen TeamSpeak-Clients einrichten.")
        f=QFormLayout(p)
        wiz.ts_enabled=QCheckBox("TeamSpeak-Modul aktiv"); wiz.ts_enabled.setChecked(True if self._is_pc_mode() else self.ts_enabled.isChecked())
        wiz.ts_host=QLineEdit(self.ts_host.text())
        wiz.ts_port=QSpinBox(); wiz.ts_port.setRange(1,65535); wiz.ts_port.setValue(self.ts_port.value())
        wiz.ts_api_key=QLineEdit(self.ts_api_key.text()); wiz.ts_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow(wiz.ts_enabled); f.addRow("ClientQuery Host:",wiz.ts_host); f.addRow("ClientQuery Port:",wiz.ts_port); f.addRow("API-Key:",wiz.ts_api_key)
        wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Papagei")
        p.setSubTitle("Kurze Aufnahme und anschließende Wiedergabe für den Mikrofontest festlegen.")
        f=QFormLayout(p)
        wiz.parrot_seconds=QSpinBox(); wiz.parrot_seconds.setRange(1,30); wiz.parrot_seconds.setSuffix(" s"); wiz.parrot_seconds.setValue(self.pc_parrot_seconds.value())
        f.addRow("Test-Aufnahmedauer:",wiz.parrot_seconds)
        note=QLabel("Der eigentliche Papagei-Test kann nach Abschluss im Reiter PC / TeamSpeak gestartet werden. Aufnahme und Wiedergabe laufen niemals gleichzeitig.")
        note.setWordWrap(True); f.addRow("",note); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Channel Commander")
        p.setSubTitle("Verhalten beim eigenen Sprechen festlegen.")
        f=QFormLayout(p)
        wiz.pc_commander=QCheckBox("Channel Commander beim Sprechen automatisch setzen")
        wiz.pc_commander.setChecked(self.pc_ts_commander_manual.isChecked())
        f.addRow(wiz.pc_commander)
        note=QLabel("Channel Commander wird nur während des eigenen Sprechens gesetzt und danach wieder entfernt.")
        note.setWordWrap(True); f.addRow("",note); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Test")
        l=QVBoxLayout(p)
        test_status=QLabel("Noch nicht getestet."); test_status.setWordWrap(True)
        test_btn=QPushButton("ClientQuery-Verbindung jetzt testen")
        def _test_pc_query():
            client=TeamSpeakClientQuery()
            try:
                client.configure(wiz.ts_host.text().strip() or "127.0.0.1",wiz.ts_port.value(),wiz.ts_api_key.text())
                info=client.test()
                test_status.setText(f"OK – ClientQuery verbunden: {info}")
            except Exception as e:
                test_status.setText(f"Fehler – {e}")
            finally:
                try: client.close()
                except Exception: pass
        test_btn.clicked.connect(_test_pc_query)
        l.addWidget(QLabel("Optionaler Verbindungstest mit den gerade eingegebenen Werten:")); l.addWidget(test_btn); l.addWidget(test_status); l.addStretch(1); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Fertig")
        l=QVBoxLayout(p)
        finish=QLabel(
            "Mit ‘Speichern & Fertig’ werden Audio-, TeamSpeak-, Papagei- und Channel-Commander-Einstellungen übernommen. "
            "Danach kann unter Einrichtung der Selbsttest / Diagnose ausgeführt werden."
        ); finish.setWordWrap(True); l.addWidget(finish); l.addStretch(1); wiz.addPage(p)

        wiz.resize(720,560)
        if wiz.exec() != QDialog.Accepted:
            self.log("PC-Einrichtungsassistent abgebrochen – keine Wizard-Werte übernommen.")
            return

        self._wizard_set_combo_from(wiz.pc_input,self.pc_parrot_input)
        self._wizard_set_combo_from(wiz.pc_output,self.pc_parrot_output)
        self.pc_parrot_seconds.setValue(wiz.parrot_seconds.value())
        self.ts_enabled.setChecked(wiz.ts_enabled.isChecked())
        self.ts_host.setText(wiz.ts_host.text().strip() or "127.0.0.1")
        self.ts_port.setValue(wiz.ts_port.value()); self.ts_api_key.setText(wiz.ts_api_key.text())
        self.pc_ts_commander_manual.setChecked(wiz.pc_commander.isChecked())
        self.save_cfg(); self._apply_operating_mode_ui(); self.update_start_status()
        self.log("PC-Einrichtungsassistent abgeschlossen und Konfiguration gespeichert.")
        QMessageBox.information(self,"Einrichtung abgeschlossen","Die PC-/TeamSpeak-Grundeinstellungen wurden gespeichert.\n\nEmpfehlung: Jetzt unter Einrichtung den Selbsttest / Diagnose ausführen.")

    def _run_gateway_setup_assistant(self):
        """Gateway wizard. It never keys PTT automatically."""
        try:
            self.refresh_ports(); self.refresh_audio_devices()
        except Exception as e:
            self.log(f"Einrichtungsassistent: Gerätesuche mit Hinweis: {e}")

        wiz=self._new_setup_wizard("FunkGateway – Funk-Gateway-Einrichtung")

        p=QWizardPage(); p.setTitle("Willkommen")
        l=QVBoxLayout(p)
        intro=QLabel("Dieser Assistent führt durch die wichtigsten Funk-Gateway-Einstellungen. Während des Assistenten wird die PTT nicht automatisch betätigt.")
        intro.setWordWrap(True); l.addWidget(intro); l.addStretch(1); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Audio")
        p.setSubTitle("Funk-Ausgang und Funk-Empfangsquelle auswählen.")
        f=QFormLayout(p)
        wiz.target_sink=QComboBox(); self._wizard_copy_combo(self.target_sink,wiz.target_sink)
        wiz.rx_source=QComboBox(); self._wizard_copy_combo(self.rx_source,wiz.rx_source)
        wiz.input_device=QComboBox(); self._wizard_copy_combo(self.input_device,wiz.input_device)
        wiz.tx_gain=QSpinBox(); wiz.tx_gain.setRange(-12,24); wiz.tx_gain.setSuffix(" dB"); wiz.tx_gain.setValue(self.tx_gain.value())
        wiz.rx_gain=QSpinBox(); wiz.rx_gain.setRange(-24,18); wiz.rx_gain.setSuffix(" dB"); wiz.rx_gain.setValue(self.rx_gain.value())
        f.addRow("Ausgang zum Funkgerät:",wiz.target_sink); f.addRow("Funk-Empfangsquelle:",wiz.rx_source); f.addRow("Mikrofon für Rufzeichenaufnahme:",wiz.input_device)
        f.addRow("TX-Verstärkung:",wiz.tx_gain); f.addRow("RX-Verstärkung:",wiz.rx_gain); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("PTT / Modem")
        p.setSubTitle("Sendeumschaltung auswählen. Der Assistent sendet nicht automatisch.")
        f=QFormLayout(p)
        wiz.ptt_method=QComboBox(); self._wizard_copy_combo(self.ptt_method,wiz.ptt_method)
        wiz.com_port=QComboBox(); wiz.com_port.setEditable(True); self._wizard_copy_combo(self.com_port,wiz.com_port)
        wiz.com_line=QComboBox(); self._wizard_copy_combo(self.com_line,wiz.com_line)
        wiz.cm_dev=QLineEdit(self.cm_dev.text()); wiz.gpio_chip=QLineEdit(self.gpio_chip.text())
        wiz.gpio_line=QSpinBox(); wiz.gpio_line.setRange(0,255); wiz.gpio_line.setValue(self.gpio_line.value())
        wiz.invert=QCheckBox("PTT invertieren"); wiz.invert.setChecked(self.invert.isChecked())
        wiz.lead=QSpinBox(); wiz.lead.setRange(0,3000); wiz.lead.setSuffix(" ms"); wiz.lead.setValue(self.lead.value())
        f.addRow("PTT-Verfahren:",wiz.ptt_method); f.addRow("COM-/USB-Port:",wiz.com_port); f.addRow("Steuerleitung:",wiz.com_line); f.addRow("CM108 Gerät:",wiz.cm_dev)
        f.addRow("GPIO-Chip:",wiz.gpio_chip); f.addRow("GPIO-Leitung:",wiz.gpio_line); f.addRow(wiz.invert); f.addRow("PTT-Vorlauf:",wiz.lead); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("RX-Erkennung")
        f=QFormLayout(p)
        wiz.rx_threshold=QSpinBox(); wiz.rx_threshold.setRange(-80,-5); wiz.rx_threshold.setSuffix(" dB"); wiz.rx_threshold.setValue(self.rx_threshold.value())
        wiz.rx_min_signal=QSpinBox(); wiz.rx_min_signal.setRange(0,3000); wiz.rx_min_signal.setSuffix(" ms"); wiz.rx_min_signal.setValue(self.rx_min_signal.value())
        wiz.rx_hang=QSpinBox(); wiz.rx_hang.setRange(100,5000); wiz.rx_hang.setSuffix(" ms"); wiz.rx_hang.setValue(self.rx_hang.value())
        wiz.roger_type=QComboBox(); self._wizard_copy_combo(self.roger_type,wiz.roger_type)
        f.addRow("RX-Erkennungsschwelle:",wiz.rx_threshold); f.addRow("Mindestdauer gültiges RX-Signal:",wiz.rx_min_signal); f.addRow("RX-Nachhaltezeit:",wiz.rx_hang); f.addRow("Rogerbeep:",wiz.roger_type); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("TeamSpeak / Mumble")
        f=QFormLayout(p)
        wiz.ts_enabled=QCheckBox("TeamSpeak-Modul aktiv"); wiz.ts_enabled.setChecked(self.ts_enabled.isChecked())
        wiz.mumble_enabled=QCheckBox("Mumble-Modul aktiv"); wiz.mumble_enabled.setChecked(self.mumble_enabled.isChecked())
        wiz.ts_host=QLineEdit(self.ts_host.text()); wiz.ts_port=QSpinBox(); wiz.ts_port.setRange(1,65535); wiz.ts_port.setValue(self.ts_port.value())
        wiz.ts_api_key=QLineEdit(self.ts_api_key.text()); wiz.ts_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow(wiz.ts_enabled); f.addRow(wiz.mumble_enabled); f.addRow("TeamSpeak ClientQuery Host:",wiz.ts_host); f.addRow("TeamSpeak ClientQuery Port:",wiz.ts_port); f.addRow("TeamSpeak API-Key:",wiz.ts_api_key); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Rufzeichen / Papagei / DTMF")
        f=QFormLayout(p)
        wiz.id_auto=QCheckBox("Automatische Rufzeichenausgabe aktiv"); wiz.id_auto.setChecked(self.id_auto.isChecked())
        wiz.id_interval=QSpinBox(); wiz.id_interval.setRange(1,1440); wiz.id_interval.setSuffix(" min"); wiz.id_interval.setValue(self.id_interval.value())
        wiz.parrot_enabled=QCheckBox("Papagei aktiv"); wiz.parrot_enabled.setChecked(self.parrot_enabled.isChecked())
        wiz.dtmf_enabled=QCheckBox("DTMF-Steuerung aktiv"); wiz.dtmf_enabled.setChecked(self.dtmf_enabled.isChecked())
        f.addRow(wiz.id_auto); f.addRow("Rufzeichen-Intervall:",wiz.id_interval); f.addRow(wiz.parrot_enabled); f.addRow(wiz.dtmf_enabled); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Gesamttest")
        l=QVBoxLayout(p)
        test_note=QLabel("Nach dem Speichern steht unter Einrichtung der Selbsttest / Diagnose bereit. Die PTT wird dabei nicht automatisch geschaltet.")
        test_note.setWordWrap(True); l.addWidget(test_note); l.addStretch(1); wiz.addPage(p)

        p=QWizardPage(); p.setTitle("Fertig")
        l=QVBoxLayout(p)
        finish=QLabel("Mit ‘Speichern & Fertig’ werden die gewählten Funk-Gateway-Werte übernommen und gespeichert.")
        finish.setWordWrap(True); l.addWidget(finish); l.addStretch(1); wiz.addPage(p)

        wiz.resize(720,560)
        if wiz.exec() != QDialog.Accepted:
            self.log("Einrichtungsassistent abgebrochen – keine Wizard-Werte übernommen."); return

        self._wizard_set_combo_from(wiz.target_sink,self.target_sink); self._wizard_set_combo_from(wiz.rx_source,self.rx_source); self._wizard_set_combo_from(wiz.input_device,self.input_device)
        self.tx_gain.setValue(wiz.tx_gain.value()); self.rx_gain.setValue(wiz.rx_gain.value())
        self._wizard_set_combo_from(wiz.ptt_method,self.ptt_method); self._wizard_set_combo_from(wiz.com_port,self.com_port); self._wizard_set_combo_from(wiz.com_line,self.com_line)
        self.cm_dev.setText(wiz.cm_dev.text().strip()); self.gpio_chip.setText(wiz.gpio_chip.text().strip()); self.gpio_line.setValue(wiz.gpio_line.value()); self.invert.setChecked(wiz.invert.isChecked()); self.lead.setValue(wiz.lead.value())
        self.rx_threshold.setValue(wiz.rx_threshold.value()); self.rx_min_signal.setValue(wiz.rx_min_signal.value()); self.rx_hang.setValue(wiz.rx_hang.value()); self._wizard_set_combo_from(wiz.roger_type,self.roger_type)
        self.ts_enabled.setChecked(wiz.ts_enabled.isChecked()); self.mumble_enabled.setChecked(wiz.mumble_enabled.isChecked()); self.ts_host.setText(wiz.ts_host.text().strip() or "127.0.0.1"); self.ts_port.setValue(wiz.ts_port.value()); self.ts_api_key.setText(wiz.ts_api_key.text())
        self.id_auto.setChecked(wiz.id_auto.isChecked()); self.id_interval.setValue(wiz.id_interval.value()); self.parrot_enabled.setChecked(wiz.parrot_enabled.isChecked()); self.dtmf_enabled.setChecked(wiz.dtmf_enabled.isChecked())
        self.save_cfg(); self._apply_operating_mode_ui(); self._apply_simple_widget_visibility(); self.update_start_status()
        self.log("Einrichtungsassistent abgeschlossen und Konfiguration gespeichert.")
        QMessageBox.information(self,"Einrichtung abgeschlossen","Die Funk-Gateway-Grundeinstellungen wurden gespeichert.\n\nEmpfehlung: Jetzt unter Einrichtung den Selbsttest / Diagnose ausführen.")

    def _setup_detect_devices(self):
        self.refresh_ports()
        self.refresh_audio_devices()
        self.refresh_pc_audio_devices()
        sink=self.target_sink.currentData()
        source=self.rx_source.currentData()
        self.setup_audio_summary.setText(
            f"Funk-Ausgang: {sink or 'nicht gewählt'}\n"
            f"Funk-RX: {source or 'nicht gewählt'}\n"
            f"Serielle Ports: {self.com_port.count()}"
        )
        self.update_start_status()

    def _setup_check_ptt(self):
        ok,detail=self._self_test_ptt()
        self.setup_ptt_summary.setText(("✓ " if ok else "✗ ")+detail)

    def _setup_check_voip(self):
        messages=[]
        if self.ts_enabled.isChecked():
            try:
                self._configure_teamspeak()
                messages.append("✓ TeamSpeak: "+str(self.ts_client.test()))
            except Exception as e:
                messages.append("✗ TeamSpeak: "+str(e))
        if self.mumble_enabled.isChecked():
            try:
                st=self.mumble_local.status()
                messages.append(("✓ " if st.get("running") else "✗ ")+"Mumble: "+self._mumble_local_status_text(st))
            except Exception as e:
                messages.append("✗ Mumble: "+str(e))
        if not messages:
            messages.append("Keine optionale VoIP-Integration aktiviert.")
        self.setup_voip_summary.setText("\n".join(messages))
        self.update_start_status()

    def build_audio(self):
        """Build the audio/routing page.

        The important distinction for users is:
        - "Ausgang zum Funkgerät" = real sound output connected to the radio.
        - "FunkGateway_TX" = virtual input used by TeamSpeak/Mumble/FRN.
        """
        w=QWidget(); f=QFormLayout(w)

        self.target_sink=QComboBox()
        self.input_device=QComboBox()

        self.threshold=QSpinBox()
        self.threshold.setRange(-80,-5)
        self.threshold.setValue(-42)
        self.threshold.setSuffix(" dB")

        self.hang=QSpinBox()
        self.hang.setRange(0,5000)
        self.hang.setValue(550)
        self.hang.setSuffix(" ms")
        self.tx_gain=QSpinBox()
        self.tx_gain.setRange(-12,24)
        self.tx_gain.setValue(0)
        self.tx_gain.setSuffix(" dB")
        self.tx_gain.setToolTip(
            "Frei einstellbare Verstärkung nur für Computer/TeamSpeak → Funk. "
            "Die VOX/PTT-Schwelle bleibt unverändert."
        )
        self.tx_db_label=QLabel("TX Eingang: -- dBFS")
        self.tx_clip_label=QLabel("TX Clipping: 0 %")

        refresh=QPushButton("Audiogeräte neu suchen")
        refresh.clicked.connect(self.refresh_audio_devices)

        create=QPushButton("FunkGateway_TX erzeugen")
        create.clicked.connect(self.create_sink)

        self.stream_combo=QComboBox()
        self.stream_combo.currentIndexChanged.connect(self._update_stream_status)

        streams_refresh=QPushButton("Audioprogramme neu suchen")
        streams_refresh.clicked.connect(self.refresh_audio_streams)

        route_btn=QPushButton("Ausgewähltes Programm zu FunkGateway_TX routen")
        route_btn.clicked.connect(self.route_selected_stream)

        self.auto_route=QCheckBox(
            "TeamSpeak / Mumble / FRN automatisch auf FunkGateway_TX halten"
        )
        self.auto_route.setChecked(True)
        self.auto_route.toggled.connect(
            self._invalidate_voip_roger_routes
        )

        self.stream_status=QLabel(
            "Noch kein Audioprogramm geprüft."
        )
        self.stream_status.setWordWrap(True)

        f.addRow("Ausgang zum Funkgerät:",self.target_sink)
        f.addRow("Mikrofon für Rufzeichenaufnahme:",self.input_device)
        f.addRow("Audio-Schaltschwelle:",self.threshold)
        f.addRow("PTT-Nachhaltezeit:",self.hang)
        f.addRow("TX-Verstärkung Richtung Funk:",self.tx_gain)
        f.addRow("",self.tx_db_label)
        f.addRow("",self.tx_clip_label)
        f.addRow(refresh)
        f.addRow(create)

        f.addRow("Laufendes Audioprogramm:",self.stream_combo)
        f.addRow(streams_refresh)
        f.addRow(route_btn)
        f.addRow(self.auto_route)
        f.addRow("",self.stream_status)

        self._build_audio_latency_settings(f)

        self.tabs.addTab(w,"Audio-Automatik")

    def _build_audio_latency_settings(self, parent_layout):
        """Create the central audio latency configuration controls."""
        from PySide6.QtWidgets import QGroupBox
        from funkgateway.audio_latency import (
            MIN_LATENCY_MS,
            MAX_LATENCY_MS,
            AudioLatencyConfig,
        )

        group = QGroupBox("Erweiterte Audiolatenzen")
        form = QFormLayout(group)

        self.audio_latency_controls = {}

        definitions = (
            ("sd_input", "SoundDevice-Aufnahme:", True),
            ("sd_output", "SoundDevice-Wiedergabe:", True),
            ("parec", "Parec-Aufnahme:", False),
            ("pacat", "Pacat-Wiedergabe:", False),
        )

        for key, label, sounddevice in definitions:
            mode = QComboBox()

            if sounddevice:
                mode.addItem("Low – niedrige Gerätelatenz", "low")
                mode.addItem("High – erhöhte Stabilität", "high")
            else:
                mode.addItem("Standard – 60 ms", "default")

            mode.addItem("Benutzerdefiniert", "custom")

            value = QSpinBox()
            value.setRange(MIN_LATENCY_MS, MAX_LATENCY_MS)
            value.setSuffix(" ms")
            value.setValue(60)
            value.setEnabled(False)

            row = QHBoxLayout()
            row.addWidget(mode, 1)
            row.addWidget(value)

            mode.currentIndexChanged.connect(
                lambda _index, m=mode, v=value:
                    v.setEnabled(m.currentData() == "custom")
            )

            self.audio_latency_controls[key] = (mode, value)
            form.addRow(label, row)

        reset = QPushButton("Latenz-Standardwerte wiederherstellen")
        reset.clicked.connect(
            lambda _checked=False:
                self._set_audio_latency_ui(AudioLatencyConfig())
        )
        form.addRow(reset)

        note = QLabel(
            "Niedrige Latenzen können die Sprachübertragung beschleunigen. "
            "Zu kleine Werte können jedoch Audioaussetzer verursachen. "
            "Die tatsächlich erreichbare Latenz hängt von der Hardware "
            "und dem Audiosystem ab. "
            "Geänderte Einstellungen werden nach dem Speichern "
            "und einem Neustart von FunkGateway wirksam. "
            "Laufende Audioverbindungen bleiben unverändert."
        )
        note.setWordWrap(True)
        form.addRow("", note)

        self.audio_latency_group = group
        parent_layout.addRow(group)

    def _audio_latency_from_ui(self):
        from funkgateway.audio_latency import AudioLatencyConfig

        data = {}

        for key, (mode, value) in self.audio_latency_controls.items():
            data[key + "_mode"] = mode.currentData()
            data[key + "_ms"] = value.value()

        return AudioLatencyConfig.from_dict(data)

    def _set_audio_latency_ui(self, config):
        from funkgateway.audio_latency import AudioLatencyConfig

        if not isinstance(config, AudioLatencyConfig):
            config = AudioLatencyConfig.from_dict(config)

        data = config.to_dict()

        for key, (mode, value) in self.audio_latency_controls.items():
            old_mode_block = mode.blockSignals(True)
            old_value_block = value.blockSignals(True)

            try:
                index = mode.findData(data[key + "_mode"])

                if index >= 0:
                    mode.setCurrentIndex(index)

                value.setValue(data[key + "_ms"])
                value.setEnabled(mode.currentData() == "custom")

            finally:
                mode.blockSignals(old_mode_block)
                value.blockSignals(old_value_block)


    def build_ptt(self):
        w=QWidget(); f=QFormLayout(w)
        self.ptt_method=QComboBox(); self.ptt_method.addItems(["Testmodus","Serieller COM-Port","CM108/CM119 GPIO","Linux GPIO"])
        self.com_port=QComboBox(); self.com_port.setEditable(True)
        self.usb_serial_hint=QLabel("")
        self.usb_serial_hint.setWordWrap(True)
        self.usb_serial_hint.setStyleSheet("color: #666; font-size: 11px;")
        self.com_line=QComboBox(); self.com_line.addItems(["RTS","DTR"])
        ports=QPushButton("Ports neu suchen"); ports.clicked.connect(self.refresh_ports)
        self.cm_dev=QLineEdit("/dev/hidraw0"); self.gpio_chip=QLineEdit("/dev/gpiochip0")
        self.gpio_line=QSpinBox(); self.gpio_line.setRange(0,255); self.gpio_line.setValue(3)
        self.invert=QCheckBox("PTT invertieren")
        self.lead=QSpinBox(); self.lead.setRange(0,3000); self.lead.setValue(250); self.lead.setSuffix(" ms")
        self.tot=QSpinBox(); self.tot.setRange(10,3600); self.tot.setValue(180); self.tot.setSuffix(" s")
        test=QPushButton("PTT testen"); test.clicked.connect(self.test_ptt)
        f.addRow("PTT-Verfahren:",self.ptt_method); f.addRow("COM-/USB-Port:",self.com_port); f.addRow(ports)
        f.addRow("",self.usb_serial_hint)
        f.addRow("Steuerleitung:",self.com_line); f.addRow("CM108 Gerät:",self.cm_dev)
        f.addRow("GPIO-Chip:",self.gpio_chip); f.addRow("GPIO-Leitung:",self.gpio_line)
        f.addRow(self.invert); f.addRow("PTT Vorlauf:",self.lead); f.addRow("TOT / max. Sendezeit:",self.tot); f.addRow(test)
        self.tabs.addTab(w,"PTT / Modem")

    def build_cos(self):
        w=QWidget(); f=QFormLayout(w)
        self.cos_manual=QCheckBox("Kanal manuell als belegt markieren")
        self.cos_manual.toggled.connect(self.update_cos_label)
        note=QLabel("Hardware-COS ist für eine kommende Version vorgesehen.\nDiese Option dient bereits zum Testen der Rufzeichen-Wartelogik.")
        f.addRow(self.cos_manual); f.addRow(note); self.tabs.addTab(w,"COS / Kanal")

    def _build_voip_roger_settings(self, parent_layout):
        group = QGroupBox("Rogerbeep – VoIP → Funk")
        form = QFormLayout(group)

        self.voip_roger_enabled = QCheckBox(
            "VoIP-Rogerbeep aktivieren"
        )
        self.voip_roger_enabled.setChecked(False)
        form.addRow(self.voip_roger_enabled)

        self.voip_roger_platforms = {}

        for key, label in (
            ("teamspeak", "TeamSpeak 3"),
            ("mumble_external", "Mumble extern"),
            ("mumble_native", "Mumble nativ"),
            ("frn", "FRN"),
            ("zello", "Zello"),
        ):
            box = QCheckBox(label)
            box.setChecked(True)
            self.voip_roger_platforms[key] = box
            form.addRow(box)

        self.voip_roger_type = QComboBox()
        self.voip_roger_type.addItems([
            "CW K (-.-)",
            "Kurzer Einzelton",
            "Doppelton",
            "Eigene WAV-Datei",
        ])

        def spin(minimum, maximum, default, suffix):
            widget = QSpinBox()
            widget.setRange(minimum, maximum)
            widget.setValue(default)
            widget.setSuffix(suffix)
            return widget

        self.voip_roger_delay = spin(0, 3000, 250, " ms")
        self.voip_roger_tail = spin(0, 3000, 150, " ms")
        self.voip_roger_freq = spin(300, 2000, 800, " Hz")
        self.voip_roger_wpm = spin(5, 40, 20, " WPM")
        self.voip_roger_volume = spin(1, 100, 70, " %")

        self.voip_roger_wav = QLineEdit()
        choose = QPushButton("WAV auswählen")
        choose.clicked.connect(self.choose_voip_roger_wav)

        row = QHBoxLayout()
        row.addWidget(self.voip_roger_wav)
        row.addWidget(choose)

        form.addRow("Rogerbeep-Typ:", self.voip_roger_type)
        form.addRow("Verzögerung:", self.voip_roger_delay)
        form.addRow("PTT-Nachlauf:", self.voip_roger_tail)
        form.addRow("Tonfrequenz:", self.voip_roger_freq)
        form.addRow("CW-Geschwindigkeit:", self.voip_roger_wpm)
        form.addRow("Lautstärke:", self.voip_roger_volume)
        form.addRow("Eigene WAV-Datei:", row)

        note = QLabel(
            "Separater Rogerbeep nach einem VoIP-Durchgang. "
            "Die PTT bleibt bis zum Ende des Rogerbeeps und "
            "der eingestellten Nachlaufzeit aktiv. "
            "Neue Sprache unterbricht den Rogerbeep. "
            "Alle Schutzfunktionen behalten Vorrang."
        )
        note.setWordWrap(True)
        form.addRow(note)

        parent_layout.addRow(group)

    def choose_voip_roger_wav(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "VoIP-Rogerbeep-WAV auswählen",
            self.voip_roger_wav.text(),
            "WAV-Dateien (*.wav *.WAV)",
        )
        if path:
            self.voip_roger_wav.setText(path)
            self.save_cfg()

    def build_roger(self):
        w=QWidget(); f=QFormLayout(w)
        self.rx_source=QComboBox()
        self.rx_source.currentIndexChanged.connect(self._refresh_rx_hardware_ports)
        self.rx_hw_port_enable=QCheckBox("Hardware-Port fest vorgeben (z. B. Shared Mic/Line-In)")
        self.rx_hw_port_enable.setToolTip(
            "Nur nötig, wenn eine Soundkarte mehrere Eingangsports für dieselbe Aufnahmequelle anbietet, "
            "zum Beispiel einen gemeinsam genutzten Mikrofon-/Line-In-Anschluss."
        )
        self.rx_hw_port=QComboBox()
        self.rx_hw_port.setEnabled(False)
        self.rx_hw_port.currentIndexChanged.connect(self._rx_hw_port_selection_changed)
        self.rx_hw_port_enable.toggled.connect(self._rx_hw_port_enabled_changed)
        self.rx_hw_port_restore=QCheckBox("Gewählten Hardware-Port beim Start und nach Audio-Neusuche wiederherstellen")
        self.rx_hw_port_restore.setChecked(True)
        self.rx_hw_port_restore.setEnabled(False)
        self.rx_hw_port_restore.toggled.connect(self._rx_hw_port_option_changed)
        self.rx_hw_port_watchdog=QCheckBox("Hardware-Port im Betrieb überwachen und automatisch zurückstellen")
        self.rx_hw_port_watchdog.setChecked(True)
        self.rx_hw_port_watchdog.setToolTip(
            "Für Shared Mic/Line-In-Anschlüsse: prüft während Funk-Gateway/Funk-Papagei regelmäßig den aktiven Port "
            "und stellt bei einem unerwünschten Wechsel automatisch den gewählten Port wieder her."
        )
        self.rx_hw_port_watchdog.setEnabled(False)
        self.rx_hw_port_watchdog.toggled.connect(self._rx_hw_port_option_changed)
        self.rx_hw_port_apply=QPushButton("Hardware-Port jetzt anwenden")
        self.rx_hw_port_apply.setEnabled(False)
        self.rx_hw_port_apply.clicked.connect(lambda: self._apply_rx_hardware_port(log_result=True))
        self.rx_hw_port_status=QLabel("Keine feste Portauswahl aktiv.")
        self.rx_hw_port_status.setWordWrap(True)
        self.rx_meter=QProgressBar(); self.rx_meter.setRange(0,100); self.rx_meter.setFormat("Funk RX %p %")
        self.rx_status=QLabel("● FUNK RX FREI")

        self.rx_threshold=QSpinBox(); self.rx_threshold.setRange(-80,-5); self.rx_threshold.setValue(-45); self.rx_threshold.setSuffix(" dB")
        self.rx_hang=QSpinBox(); self.rx_hang.setRange(100,5000); self.rx_hang.setValue(550); self.rx_hang.setSuffix(" ms")

        self.rx_gain=QSpinBox()
        self.rx_gain.setRange(-24,18)
        self.rx_gain.setValue(0)
        self.rx_gain.setSuffix(" dB")
        self.rx_gain.setToolTip(
            "Frei einstellbarer Pegel Funk → Computer. Die RX-Erkennung arbeitet "
            "weiterhin mit dem unverstärkten Eingangssignal."
        )
        self.rx_db_label=QLabel("RX Pegel: -- dBFS")
        self.rx_hysteresis=QSpinBox(); self.rx_hysteresis.setRange(0,20); self.rx_hysteresis.setValue(3); self.rx_hysteresis.setSuffix(" dB")
        self.rx_min_signal=QSpinBox(); self.rx_min_signal.setRange(0,3000); self.rx_min_signal.setValue(200); self.rx_min_signal.setSuffix(" ms")
        self.rx_ignore_after_roger=QSpinBox(); self.rx_ignore_after_roger.setRange(0,10000); self.rx_ignore_after_roger.setValue(3000); self.rx_ignore_after_roger.setSuffix(" ms")
        self.roger_min_free=QSpinBox(); self.roger_min_free.setRange(0,5000); self.roger_min_free.setValue(300); self.roger_min_free.setSuffix(" ms")
        self.roger_cooldown=QSpinBox(); self.roger_cooldown.setRange(0,30000); self.roger_cooldown.setValue(5000); self.roger_cooldown.setSuffix(" ms")
        self.diagnostic_mode=QCheckBox("Diagnoseprotokoll für RX/Rogerbeep")

        self.roger_type=QComboBox(); self.roger_type.addItems([
            "Aus", "CW K (-.-)", "Kurzer Einzelton", "Doppelton", "Eigene WAV-Datei"
        ])
        self.roger_delay=QSpinBox(); self.roger_delay.setRange(0,3000); self.roger_delay.setValue(250); self.roger_delay.setSuffix(" ms")
        self.roger_freq=QSpinBox(); self.roger_freq.setRange(300,2000); self.roger_freq.setValue(800); self.roger_freq.setSuffix(" Hz")
        self.roger_wpm=QSpinBox(); self.roger_wpm.setRange(5,40); self.roger_wpm.setValue(20); self.roger_wpm.setSuffix(" WPM")
        self.roger_volume=QSpinBox(); self.roger_volume.setRange(1,100); self.roger_volume.setValue(70); self.roger_volume.setSuffix(" %")
        self.roger_wav=QLineEdit(); choose=QPushButton("WAV auswählen"); choose.clicked.connect(self.choose_roger_wav)
        row=QHBoxLayout(); row.addWidget(self.roger_wav); row.addWidget(choose)
        test=QPushButton("Rogerbeep über Funk testen"); test.clicked.connect(self.test_roger_beep)

        note=QLabel(
            "Der Rogerbeep wird nach dem Ende eines empfangenen HF-Durchgangs direkt "
            "über den Funkgeräte-Ausgang gesendet. Er wird nicht in TeamSpeak/Computer eingespeist."
        ); note.setWordWrap(True)

        f.addRow("Funk-Empfangsquelle:",self.rx_source)
        f.addRow(self.rx_hw_port_enable)
        f.addRow("Hardware-Eingangsport:",self.rx_hw_port)
        f.addRow(self.rx_hw_port_restore)
        f.addRow(self.rx_hw_port_watchdog)
        f.addRow(self.rx_hw_port_apply)
        f.addRow("",self.rx_hw_port_status)
        f.addRow(self.rx_status); f.addRow(self.rx_meter)
        f.addRow("RX-Erkennungsschwelle (EIN):",self.rx_threshold)
        f.addRow("RX-Hysterese:",self.rx_hysteresis)
        f.addRow("Mindestdauer gültiges RX-Signal:",self.rx_min_signal)
        f.addRow("RX-Nachhaltezeit:",self.rx_hang)
        f.addRow("RX-Verstärkung Richtung Computer:",self.rx_gain)
        f.addRow("",self.rx_db_label)
        rx_note=QLabel(
            "FunkGateway erzeugt automatisch die Aufnahmequelle FunkGateway_RX_Input. "
            "In TeamSpeak, Mumble, TeamTalk, Zello usw. Aufnahme und Wiedergabe auf Standard/Default lassen; "
            "FunkGateway routet unterstützte VoIP-Clients je nach Betriebsart automatisch."
        )
        rx_note.setWordWrap(True)
        f.addRow("",rx_note)
        f.addRow("Rogerbeep:",self.roger_type)
        f.addRow("Mindest-Frei-Zeit vor Beep:",self.roger_min_free)
        f.addRow("Zusätzliche Verzögerung nach RX-Ende:",self.roger_delay)
        f.addRow("RX-Sperrzeit nach Rogerbeep:",self.rx_ignore_after_roger)
        f.addRow("Rogerbeep-Cooldown:",self.roger_cooldown)
        f.addRow(self.diagnostic_mode)
        f.addRow("Tonfrequenz:",self.roger_freq)
        f.addRow("CW-Geschwindigkeit:",self.roger_wpm)
        f.addRow("Rogerbeep-Lautstärke:",self.roger_volume)
        f.addRow("Eigene WAV:",row)
        f.addRow("",self._default_wav_hint_label())
        f.addRow(test); f.addRow(note)
        self.tabs.addTab(w,"RX / Rogerbeep")
        self._build_voip_roger_settings(f)

    def build_ids(self):
        w=QWidget(); f=QFormLayout(w)
        self.id_file=QLineEdit(); choose=QPushButton("WAV auswählen"); choose.clicked.connect(self.choose_id)
        row=QHBoxLayout(); row.addWidget(self.id_file); row.addWidget(choose)
        self.id_interval=QSpinBox(); self.id_interval.setRange(1,1440); self.id_interval.setValue(10); self.id_interval.setSuffix(" min")
        self.id_record_seconds=QSpinBox(); self.id_record_seconds.setRange(1,300); self.id_record_seconds.setValue(8); self.id_record_seconds.setSuffix(" s")
        rec=QPushButton("Rufzeichenansage aufnehmen"); rec.clicked.connect(self.record_id)
        prev=QPushButton("Rufzeichenansage anhören"); prev.clicked.connect(self.preview_id)
        self.id_auto=QCheckBox("Automatische Rufzeichenausgabe aktiv"); self.id_auto.setChecked(True)
        self.id_wait_free=QCheckBox("Bei belegtem Kanal warten"); self.id_wait_free.setChecked(True)
        self.id_free_wait_ms=QSpinBox(); self.id_free_wait_ms.setRange(0,30000); self.id_free_wait_ms.setValue(1500); self.id_free_wait_ms.setSuffix(" ms")
        self.id_free_wait_ms.setToolTip("So lange muss der Funk-/VoIP-Weg frei bleiben, bevor eine fällige Bake startet. Standard: 1500 ms.")
        safe_note=QLabel(
            "Eine fällige Bake wird nur einmal vorgemerkt. Sie wartet auf freien Funk-RX, "
            "freien VoIP/TX-Weg und das Ende interner Aussendungen. Erst nach dem tatsächlichen "
            "Ende der Bake beginnt das eingestellte Intervall erneut."
        ); safe_note.setWordWrap(True)
        f.addRow("Ansage:",row)
        f.addRow("",self._default_wav_hint_label())
        f.addRow("Intervall:",self.id_interval); f.addRow("Aufnahmedauer:",self.id_record_seconds)
        f.addRow(rec); f.addRow(prev); f.addRow(self.id_auto); f.addRow(self.id_wait_free)
        f.addRow("Freiwartezeit vor Bake:",self.id_free_wait_ms)
        f.addRow("",safe_note)
        self.tabs.addTab(w,"Rufzeichen")

    def build_tools(self):
        w=QWidget(); f=QFormLayout(w)
        self.cw_text=QLineEdit(); self.cw_wpm=QSpinBox(); self.cw_wpm.setRange(5,40); self.cw_wpm.setValue(18)
        self.cw_freq=QSpinBox(); self.cw_freq.setRange(300,2000); self.cw_freq.setValue(700); self.cw_freq.setSuffix(" Hz")
        cwb=QPushButton("CW senden"); cwb.clicked.connect(self.send_cw)
        self.dtmf_text=QLineEdit(); dtb=QPushButton("DTMF senden"); dtb.clicked.connect(self.send_dtmf)
        f.addRow("CW Text:",self.cw_text); f.addRow("CW WPM:",self.cw_wpm); f.addRow("CW Ton:",self.cw_freq); f.addRow(cwb)
        f.addRow("DTMF:",self.dtmf_text); f.addRow(dtb); self.tabs.addTab(w,"CW / DTMF")

        # Papagei / Echotest
        parrot_box=QWidget()
        pf=QFormLayout(parrot_box)
        self.parrot_enabled=QCheckBox("Papagei aktiv")
        self.parrot_max_seconds=QSpinBox(); self.parrot_max_seconds.setRange(1,180); self.parrot_max_seconds.setValue(30); self.parrot_max_seconds.setSuffix(" s")
        self.parrot_rx_prebuffer_ms=QSpinBox(); self.parrot_rx_prebuffer_ms.setRange(0,5000); self.parrot_rx_prebuffer_ms.setValue(1500); self.parrot_rx_prebuffer_ms.setSuffix(" ms")
        self.parrot_delay_ms=QSpinBox(); self.parrot_delay_ms.setRange(0,10000); self.parrot_delay_ms.setValue(1000); self.parrot_delay_ms.setSuffix(" ms")
        self.parrot_lead_ms=QSpinBox(); self.parrot_lead_ms.setRange(0,10000); self.parrot_lead_ms.setValue(1200); self.parrot_lead_ms.setSuffix(" ms")
        self.parrot_mute_voip=QCheckBox("VoIP während Papageibetrieb stummschalten"); self.parrot_mute_voip.setChecked(True)
        self.parrot_enabled.toggled.connect(lambda _=False:self._refresh_rx_forward_mute())
        self.parrot_enabled.toggled.connect(self._parrot_mode_toggled)
        self.parrot_mute_voip.toggled.connect(lambda _=False:self._refresh_rx_forward_mute())
        self.parrot_mute_voip.toggled.connect(lambda _=False:self._sync_parrot_voip_playback_mute())
        self.parrot_mute_voip.toggled.connect(lambda _=False:self._set_tx_forward_muted(False))
        self.parrot_return_guard=QCheckBox("Rücklaufschutz nach Papagei-Wiedergabe verwenden"); self.parrot_return_guard.setChecked(True)
        self.parrot_roger=QCheckBox("Rogerbeep nach Papagei-Wiedergabe senden"); self.parrot_roger.setChecked(False)
        self.parrot_channel_commander=QCheckBox("Channel Commander während Papagei-Wiedergabe setzen")
        self.parrot_channel_commander.setChecked(False)

        self.parrot_beacon_enabled=QCheckBox("Papageibake aktiv"); self.parrot_beacon_enabled.setChecked(True)
        self.parrot_beacon_file=QLineEdit()
        pbrowse=QPushButton("WAV auswählen")
        pbrowse.clicked.connect(lambda:self.choose_protection_wav(self.parrot_beacon_file))
        prow=QHBoxLayout(); prow.addWidget(self.parrot_beacon_file); prow.addWidget(pbrowse)
        self.parrot_beacon_interval=QSpinBox(); self.parrot_beacon_interval.setRange(1,120); self.parrot_beacon_interval.setValue(10); self.parrot_beacon_interval.setSuffix(" min")
        self.parrot_beacon_free_wait_ms=QSpinBox(); self.parrot_beacon_free_wait_ms.setRange(0,30000); self.parrot_beacon_free_wait_ms.setValue(1500); self.parrot_beacon_free_wait_ms.setSuffix(" ms")
        self.parrot_beacon_lead_ms=QSpinBox(); self.parrot_beacon_lead_ms.setRange(0,10000); self.parrot_beacon_lead_ms.setValue(1200); self.parrot_beacon_lead_ms.setSuffix(" ms")
        self.parrot_beacon_tail_ms=QSpinBox(); self.parrot_beacon_tail_ms.setRange(0,5000); self.parrot_beacon_tail_ms.setValue(800); self.parrot_beacon_tail_ms.setSuffix(" ms")

        for widget,tip in {
            self.parrot_max_seconds:"Maximale Dauer eines aufgenommenen Funkdurchgangs. Standard: 30 Sekunden.",
            self.parrot_rx_prebuffer_ms:"Audio vor der eigentlichen RX-Erkennung, das an den Anfang der Papagei-Aufnahme gesetzt wird. Standard: 1500 ms.",
            self.parrot_delay_ms:"Wartezeit nach erkanntem Funkende bis zur Rücksendung. Standard: 1000 ms.",
            self.parrot_lead_ms:"Zeit zwischen PTT EIN und Start der Papagei-Wiedergabe. Damit wird der Anfang nicht verschluckt. Standard: 1200 ms.",
            self.parrot_beacon_interval:"Intervall der Papageibake. Der Timer startet erst nach tatsächlichem Ende der Bake neu. Standard: 10 Minuten.",
            self.parrot_beacon_free_wait_ms:"So lange muss der Kanal frei sein, bevor die Papageibake gesendet wird. Standard: 1500 ms.",
            self.parrot_beacon_lead_ms:"Zeit zwischen PTT EIN und Start der Papageibaken-WAV. Standard: 1200 ms.",
            self.parrot_beacon_tail_ms:"Zusätzliche Zeit nach Ende der Papageibaken-WAV, bevor PTT ausgeschaltet wird. Verhindert abgeschnittene Audio-Enden. Standard: 800 ms."
        }.items():
            widget.setToolTip(tip)

        pnote=QLabel(
            "Im Papageibetrieb wird die normale Rufzeichenbake pausiert. Funk-RX wird aufgenommen "
            "und nach erkanntem Funkende automatisch zurückgesendet. Ist „VoIP während Papageibetrieb "
            "stummschalten“ aktiv, werden bekannte TeamSpeak-/Mumble-/FRN-/Zello-/Discord-Wiedergabestreams "
            "auf FunkGateway_TX tatsächlich stummgeschaltet. Zusätzlich wird im Papageibetrieb der "
            "gesamte gemischte FunkGateway_TX-Monitor zum Funkgerät gesperrt. Papagei-, Bake- und "
            "Vollzugsmeldungs-WAVs laufen dabei direkt zum Funkgeräte-Ausgang. Dadurch kann laufendes "
            "TeamSpeak-/Mumble-Audio nicht mehr in eine Papagei-Aussendung hineingemischt werden."
        ); pnote.setWordWrap(True)

        pf.addRow("",self.parrot_enabled)
        pf.addRow("Maximale Aufnahmedauer:",self.parrot_max_seconds)
        pf.addRow("RX-Vorlaufpuffer:",self.parrot_rx_prebuffer_ms)
        pf.addRow("Wartezeit nach Funkende:",self.parrot_delay_ms)
        pf.addRow("PTT-Vorlauf vor Wiedergabe:",self.parrot_lead_ms)
        pf.addRow("",self.parrot_mute_voip)
        pf.addRow("",self.parrot_return_guard)
        pf.addRow("",self.parrot_roger)
        pf.addRow("",self.parrot_channel_commander)
        pf.addRow(QLabel("<b>Papageibake</b>"))
        pf.addRow("",self.parrot_beacon_enabled)
        pf.addRow("Papageibake WAV:",prow)
        pf.addRow("Papageibake Intervall:",self.parrot_beacon_interval)
        pf.addRow("Freiwartezeit:",self.parrot_beacon_free_wait_ms)
        pf.addRow("PTT-Vorlauf Papageibake:",self.parrot_beacon_lead_ms)
        pf.addRow("PTT-Nachlauf Papageibake:",self.parrot_beacon_tail_ms)
        pf.addRow("",pnote)
        self.tabs.addTab(parrot_box,"Papagei")

    def build_pc_mode(self):
        """Simplified desktop/TeamSpeak surface without radio/PTT functions."""
        w=QWidget()
        v=QVBoxLayout(w)

        title=QLabel(
            "<h2>PC / TeamSpeak</h2>"
            "<p>Vereinfachter Betrieb für einen normalen PC-Benutzer. "
            "HF, PTT, COS, Funk-RX und Funkgeräte-Audio sind in dieser Betriebsart deaktiviert.</p>"
        )
        title.setWordWrap(True)
        v.addWidget(title)

        tsbox=QGroupBox("TeamSpeak")
        tf=QFormLayout(tsbox)
        self.pc_ts_commander_manual=QCheckBox("Channel Commander beim Sprechen automatisch setzen")
        self.pc_ts_commander_manual.setToolTip(
            "Setzt Channel Commander nur solange der eigene TeamSpeak-Client tatsächlich spricht. "
            "Sobald du aufhörst zu sprechen, wird Channel Commander wieder entfernt. "
            "Dafür muss das TeamSpeak-Modul unter Integrationen aktiviert sein."
        )
        self.pc_ts_commander_manual.toggled.connect(self._pc_commander_toggled)
        self.pc_ts_status=QLabel("TeamSpeak: noch nicht geprüft")
        self.pc_ts_status.setWordWrap(True)
        pc_ts_test=QPushButton("TeamSpeak-Verbindung testen")
        pc_ts_test.clicked.connect(self.test_teamspeak)
        tf.addRow(self.pc_ts_commander_manual)
        tf.addRow(pc_ts_test)
        tf.addRow("",self.pc_ts_status)
        v.addWidget(tsbox)

        pbox=QGroupBox("PC-Papagei / Mikrofontest")
        pf=QFormLayout(pbox)
        self.pc_parrot_input=QComboBox()
        self.pc_parrot_output=QComboBox()
        self.pc_parrot_seconds=QSpinBox()
        self.pc_parrot_seconds.setRange(1,30)
        self.pc_parrot_seconds.setValue(5)
        self.pc_parrot_seconds.setSuffix(" s")
        self.pc_parrot_start=QPushButton("Aufnehmen und danach wiedergeben")
        self.pc_parrot_stop=QPushButton("Papagei stoppen")
        self.pc_parrot_stop.setEnabled(False)
        self.pc_parrot_status=QLabel("Bereit")
        self.pc_parrot_status.setWordWrap(True)
        refresh=QPushButton("Audiogeräte neu laden")
        refresh.clicked.connect(self.refresh_pc_audio_devices)

        self.pc_hw_port_enable=QCheckBox("Hardware-Port fest vorgeben (z. B. Front-/Rear-Mic oder Line-In)")
        self.pc_hw_port=QComboBox()
        self.pc_hw_port.setEnabled(False)
        self.pc_hw_port_restore=QCheckBox("Gewählten Hardware-Port nach Audio-Neusuche und beim PC-User-Start wiederherstellen")
        self.pc_hw_port_restore.setChecked(True)
        self.pc_hw_port_restore.setEnabled(False)
        self.pc_hw_port_watchdog=QCheckBox("Hardware-Port im PC-User-Betrieb überwachen und automatisch zurückstellen")
        self.pc_hw_port_watchdog.setChecked(True)
        self.pc_hw_port_watchdog.setEnabled(False)
        self.pc_hw_port_apply=QPushButton("Hardware-Port jetzt anwenden")
        self.pc_hw_port_apply.setEnabled(False)
        self.pc_hw_port_status=QLabel("Keine feste Hardware-Port-Auswahl aktiv.")
        self.pc_hw_port_status.setWordWrap(True)
        self.pc_hw_port_enable.toggled.connect(self._pc_hw_port_enabled_changed)
        self.pc_hw_port_apply.clicked.connect(lambda:self._apply_pc_hardware_port(log_result=True))
        self.pc_parrot_input.currentIndexChanged.connect(self._pc_audio_input_changed)

        self.pc_parrot_start.clicked.connect(self.start_pc_parrot)
        self.pc_parrot_stop.clicked.connect(self.stop_pc_parrot)
        row=QHBoxLayout()
        row.addWidget(self.pc_parrot_start)
        row.addWidget(self.pc_parrot_stop)
        pf.addRow("Mikrofon:",self.pc_parrot_input)
        pf.addRow("Wiedergabe:",self.pc_parrot_output)
        pf.addRow(self.pc_hw_port_enable)
        pf.addRow("Hardware-Port:",self.pc_hw_port)
        pf.addRow(self.pc_hw_port_restore)
        pf.addRow(self.pc_hw_port_watchdog)
        pf.addRow(self.pc_hw_port_apply)
        pf.addRow("",self.pc_hw_port_status)
        pf.addRow("Aufnahmedauer:",self.pc_parrot_seconds)
        pf.addRow(refresh)
        pf.addRow(row)
        pf.addRow("",self.pc_parrot_status)
        note=QLabel(
            "Der PC-Papagei ist absichtlich rückkopplungssicher aufgebaut: "
            "Zuerst wird nur aufgenommen. Erst nach Ende der Aufnahme wird die Aufnahme "
            "auf dem gewählten Ausgang wiedergegeben. Aufnahme und Wiedergabe laufen "
            "nicht gleichzeitig. Es wird kein Funkgeräte-PTT betätigt."
        )
        note.setWordWrap(True)
        pf.addRow("",note)
        v.addWidget(pbox)

        hint=QLabel(
            "<b>PC-Modus:</b> Die normale FunkGateway-Oberfläche wird ausgeblendet. "
            "TeamSpeak, Moderation, Updates, Protokoll und Hilfe bleiben verfügbar. "
            "Zurück auf „Funk-Gateway“ schaltet die vollständige Funkoberfläche wieder frei."
        )
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addStretch(1)

        self.tabs.addTab(w,"PC / TeamSpeak")
        self.refresh_pc_audio_devices()

    def build_voip_parrot(self):
        """Platform-neutral VoIP parrot for TeamSpeak, Mumble, TeamTalk, etc."""
        w=QWidget()
        v=QVBoxLayout(w)

        title=QLabel(
            "<h2>VoIP-Papagei</h2>"
            "<p>Dieser Papagei ist vom lokalen PC-Mikrofontest und vom Funk-Papagei getrennt. "
            "Er nimmt Audio aus einer frei wählbaren PulseAudio/PipeWire-Quelle auf und gibt den "
            "Durchgang anschließend über einen eigenen virtuellen VoIP-Mikrofoneingang zurück.</p>"
        )
        title.setWordWrap(True)
        v.addWidget(title)

        box=QGroupBox("VoIP-Papagei")
        f=QFormLayout(box)
        self.voip_parrot_enabled=QCheckBox("VoIP-Papagei aktiv")
        self.voip_parrot_input=QComboBox()
        self.voip_parrot_expert_source=QCheckBox("Expertenquelle verwenden")
        self.voip_parrot_expert_source.setChecked(False)
        self.voip_parrot_expert_source.toggled.connect(self._voip_parrot_expert_source_toggled)
        self.voip_parrot_threshold=QSpinBox(); self.voip_parrot_threshold.setRange(-80,-5); self.voip_parrot_threshold.setValue(-42); self.voip_parrot_threshold.setSuffix(" dBFS")
        self.voip_parrot_prebuffer_ms=QSpinBox(); self.voip_parrot_prebuffer_ms.setRange(0,5000); self.voip_parrot_prebuffer_ms.setValue(1500); self.voip_parrot_prebuffer_ms.setSuffix(" ms")
        self.voip_parrot_hang_ms=QSpinBox(); self.voip_parrot_hang_ms.setRange(100,5000); self.voip_parrot_hang_ms.setValue(700); self.voip_parrot_hang_ms.setSuffix(" ms")
        self.voip_parrot_delay_ms=QSpinBox(); self.voip_parrot_delay_ms.setRange(0,10000); self.voip_parrot_delay_ms.setValue(750); self.voip_parrot_delay_ms.setSuffix(" ms")
        self.voip_parrot_max_seconds=QSpinBox(); self.voip_parrot_max_seconds.setRange(1,300); self.voip_parrot_max_seconds.setValue(30); self.voip_parrot_max_seconds.setSuffix(" s")
        self.voip_parrot_guard_ms=QSpinBox(); self.voip_parrot_guard_ms.setRange(0,10000); self.voip_parrot_guard_ms.setValue(1200); self.voip_parrot_guard_ms.setSuffix(" ms")
        self.voip_parrot_auto_route=QCheckBox("VoIP-Client automatisch auf Papagei-RX/TX routen (empfohlen)")
        self.voip_parrot_auto_route.setChecked(True)
        self.voip_parrot_auto_route.toggled.connect(
            self._invalidate_voip_roger_routes
        )
        self.voip_parrot_commander=QCheckBox("Channel Commander während Papagei-Rückgabe setzen")
        self.voip_parrot_commander.setChecked(False)
        self.voip_parrot_status=QLabel("Bereit")
        self.voip_parrot_status.setWordWrap(True)
        self.voip_parrot_virtual_rx=QLabel("FunkGateway_VoIP_Parrot_RX")
        self.voip_parrot_virtual_rx.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.voip_parrot_virtual_source=QLabel("FunkGateway_VoIP_Parrot_Input")
        self.voip_parrot_virtual_source.setTextInteractionFlags(Qt.TextSelectableByMouse)

        refresh=QPushButton("VoIP-Audioquellen neu laden")
        refresh.clicked.connect(self.refresh_voip_parrot_sources)
        start=QPushButton("VoIP-Papagei starten")
        stop=QPushButton("VoIP-Papagei stoppen")
        self.voip_parrot_start_btn=start; self.voip_parrot_stop_btn=stop
        stop.setEnabled(False)
        start.clicked.connect(lambda: self.voip_parrot_enabled.setChecked(True))
        stop.clicked.connect(lambda: self.voip_parrot_enabled.setChecked(False))
        self.voip_parrot_enabled.toggled.connect(self._voip_parrot_enabled_toggled)

        row=QHBoxLayout(); row.addWidget(start); row.addWidget(stop)
        f.addRow("Eingangsquelle (VoIP-Audio):",self.voip_parrot_input)
        f.addRow("",self.voip_parrot_expert_source)
        f.addRow("Spracherkennungsschwelle:",self.voip_parrot_threshold)
        f.addRow("Vorlaufpuffer:",self.voip_parrot_prebuffer_ms)
        f.addRow("Nachlauf / Sprachende:",self.voip_parrot_hang_ms)
        f.addRow("Pause vor Rückgabe:",self.voip_parrot_delay_ms)
        f.addRow("Maximale Sprechzeit:",self.voip_parrot_max_seconds)
        f.addRow("Rückkopplungssperre nach Wiedergabe:",self.voip_parrot_guard_ms)
        f.addRow("",self.voip_parrot_auto_route)
        f.addRow("",self.voip_parrot_commander)
        f.addRow("VoIP-Wiedergabegerät (RX):",self.voip_parrot_virtual_rx)
        f.addRow("Virtuelles VoIP-Mikrofon (TX):",self.voip_parrot_virtual_source)
        f.addRow(refresh)
        f.addRow(row)
        f.addRow("",self.voip_parrot_enabled)
        f.addRow("Status:",self.voip_parrot_status)

        note=QLabel(
            "<b>Empfohlene Einrichtung im VoIP-Programm:</b> Wiedergabe und Mikrofon auf <b>Standard/Default</b> lassen. "
            "FunkGateway routet unterstützte Clients je nach Betriebsart automatisch. Im VoIP-Papagei gehen RX und TX "
            "temporär über <b>FunkGateway_VoIP_Parrot_RX</b> und <b>FunkGateway_VoIP_Parrot_Input</b>; beim Wechsel auf "
            "PC-User oder Funk-Gateway werden die laufenden Streams automatisch auf deren Sollgeräte umgelegt. FunkGateway lauscht "
            "standardmäßig fest auf dem Monitor des RX-Geräts. Nur mit „Expertenquelle verwenden“ kann für Sonderfälle eine andere Quelle gewählt werden. "
            "Der Vorlaufpuffer hängt Audio von unmittelbar vor der Spracherkennung an den Anfang "
            "des Durchgangs. Während der Rückgabe wird nicht neu aufgenommen; zusätzlich verhindert die "
            "Rückkopplungssperre eine erneute Aufnahme der eigenen Wiedergabe. Die maximale Sprechzeit "
            "begrenzt einen einzelnen aufgenommenen Durchgang."
        )
        note.setWordWrap(True)
        v.addWidget(box)
        v.addWidget(note)
        v.addStretch(1)
        self.tabs.addTab(w,"VoIP-Papagei")

        self.voip_parrot_ui_timer=QTimer(self)
        self.voip_parrot_ui_timer.setInterval(150)
        self.voip_parrot_ui_timer.timeout.connect(self._update_voip_parrot_ui)
        self.voip_parrot_ui_timer.start()
        self.refresh_voip_parrot_sources()

    def _ensure_voip_parrot_virtual_audio(self):
        """Create a null sink + regular remapped source used as VoIP microphone."""
        if shutil.which("pactl") is None:
            raise RuntimeError("pactl fehlt")
        sinks=[name for name,_ in self._pactl_list_short("sink")]
        if "funkgateway_voip_parrot_rx" not in sinks:
            r=subprocess.run([
                "pactl","load-module","module-null-sink",
                "sink_name=funkgateway_voip_parrot_rx",
                "sink_properties=device.description=FunkGateway_VoIP_Parrot_RX"
            ],capture_output=True,text=True,timeout=5,check=False)
            if r.returncode!=0:
                raise RuntimeError((r.stderr or r.stdout or "VoIP-Papagei-RX konnte nicht erzeugt werden").strip())
        if "funkgateway_voip_parrot" not in sinks:
            r=subprocess.run([
                "pactl","load-module","module-null-sink",
                "sink_name=funkgateway_voip_parrot",
                "sink_properties=device.description=FunkGateway_VoIP_Parrot"
            ],capture_output=True,text=True,timeout=5,check=False)
            if r.returncode!=0:
                raise RuntimeError((r.stderr or r.stdout or "module-null-sink konnte nicht geladen werden").strip())
        sources=[name for name,_ in self._pactl_list_short("source")]
        if "funkgateway_voip_parrot_source" not in sources:
            r=subprocess.run([
                "pactl","load-module","module-remap-source",
                "master=funkgateway_voip_parrot.monitor",
                "source_name=funkgateway_voip_parrot_source",
                "source_properties=device.description=FunkGateway_VoIP_Parrot_Input"
            ],capture_output=True,text=True,timeout=5,check=False)
            if r.returncode!=0:
                raise RuntimeError((r.stderr or r.stdout or "module-remap-source konnte nicht geladen werden").strip())

    def _voip_parrot_expert_source_toggled(self, checked):
        if hasattr(self,"voip_parrot_input"):
            self.voip_parrot_input.setEnabled(bool(checked))
        if not checked and hasattr(self,"voip_parrot_input"):
            dedicated_rx="funkgateway_voip_parrot_rx.monitor"
            i=self.voip_parrot_input.findData(dedicated_rx)
            if i>=0:
                self.voip_parrot_input.setCurrentIndex(i)
        try: self.save_cfg()
        except Exception: pass

    def refresh_voip_parrot_sources(self):
        if not hasattr(self,"voip_parrot_input"):
            return
        expert=bool(self.voip_parrot_expert_source.isChecked()) if hasattr(self,"voip_parrot_expert_source") else False
        wanted=(self.voip_parrot_input.currentData() or getattr(self,"_wanted_voip_parrot_input",None)) if expert else None
        self.voip_parrot_input.clear()
        if shutil.which("parec") is None or shutil.which("paplay") is None or shutil.which("pactl") is None:
            self.voip_parrot_input.addItem("PulseAudio/PipeWire-Werkzeuge fehlen",None)
            self.voip_parrot_status_text="parec, paplay und pactl werden benötigt."
            return
        try:
            self._ensure_voip_parrot_virtual_audio()
        except Exception as e:
            self.voip_parrot_status_text=f"Virtuelles VoIP-Audio konnte nicht erzeugt werden: {e}"
        default_source=self._pactl_default("source")
        dedicated_rx="funkgateway_voip_parrot_rx.monitor"
        names=[]
        if dedicated_rx:
            names.append(dedicated_rx)
        if default_source and default_source not in names:
            names.append(default_source)
        for name,_ in self._pactl_list_short("source"):
            if name not in names and name != "funkgateway_voip_parrot_source":
                names.append(name)
        for name in names:
            if name==dedicated_rx:
                label=f"Empfohlen – FunkGateway VoIP Papagei RX ({name})"
            else:
                label=(f"Systemstandard – {name}" if name==default_source else name)
            self.voip_parrot_input.addItem(label,name)
        target=(wanted or dedicated_rx) if expert else dedicated_rx
        if target:
            i=self.voip_parrot_input.findData(target)
            if i>=0: self.voip_parrot_input.setCurrentIndex(i)
        self.voip_parrot_input.setEnabled(expert)
        if self.voip_parrot_input.count() and self.voip_parrot_status_text.startswith("Bereit"):
            self.voip_parrot_status_text="Bereit"

    def _voip_parrot_enabled_toggled(self, checked):
        if checked and self._is_voip_parrot_mode():
            self.start_voip_parrot()
        elif not checked:
            self.stop_voip_parrot()
        try: self.save_cfg()
        except Exception: pass

    def _voip_parrot_settings_snapshot(self):
        """Read all Qt settings on the GUI thread before the worker starts."""
        return {
            "source":(self.voip_parrot_input.currentData() if self.voip_parrot_expert_source.isChecked() else "funkgateway_voip_parrot_rx.monitor"),
            "threshold":int(self.voip_parrot_threshold.value()),
            "prebuffer_ms":int(self.voip_parrot_prebuffer_ms.value()),
            "hang_ms":int(self.voip_parrot_hang_ms.value()),
            "delay_ms":int(self.voip_parrot_delay_ms.value()),
            "max_seconds":int(self.voip_parrot_max_seconds.value()),
            "guard_ms":int(self.voip_parrot_guard_ms.value()),
            "commander":bool(self.voip_parrot_commander.isChecked()),
            "auto_route":bool(self.voip_parrot_auto_route.isChecked()),
        }

    def start_voip_parrot(self):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not self._is_voip_parrot_mode():
            self.voip_parrot_status_text="Bitte Betriebsart VoIP-Papagei auswählen."
            return
        if self.voip_parrot_running:
            return
        cfg=self._voip_parrot_settings_snapshot()
        if not cfg["source"]:
            self.voip_parrot_status_text="Keine VoIP-Eingangsquelle ausgewählt."
            return
        try:
            self._ensure_voip_parrot_virtual_audio()
        except Exception as e:
            self.voip_parrot_status_text=f"Start fehlgeschlagen: {e}"
            return
        self._cleanup_voip_parrot_temp()
        self.voip_parrot_stop.clear()
        self.voip_parrot_running=True
        self.voip_parrot_phase="listen"
        self.voip_parrot_status_text="Lauscht auf VoIP-Audio …"
        self.voip_parrot_start_btn.setEnabled(False)
        self.voip_parrot_stop_btn.setEnabled(True)
        self._voip_saved_sink_routes={}
        self._voip_saved_source_routes={}
        if self.voip_parrot_auto_route.isChecked():
            self._route_voip_clients_to_parrot_rx()
            self.voip_parrot_route_timer=QTimer(self)
            self.voip_parrot_route_timer.setInterval(1000)
            self.voip_parrot_route_timer.timeout.connect(self._route_voip_clients_to_parrot_rx)
            self.voip_parrot_route_timer.start()
        self.voip_parrot_thread=threading.Thread(target=self._voip_parrot_worker,args=(cfg,),daemon=True)
        self.voip_parrot_thread.start()
        self.log("VoIP-Papagei gestartet.")

    def _cleanup_voip_parrot_temp(self):
        """Remove the temporary VoIP-parrot WAV after use or abort."""
        try:
            self.voip_parrot_temp_file.unlink(missing_ok=True)
        except Exception as e:
            try: self.log(f"VoIP-Papagei: temporäre WAV konnte nicht gelöscht werden: {e}")
            except Exception: pass

    def stop_voip_parrot(self):
        self.voip_parrot_stop.set()
        for proc in (getattr(self,"voip_parrot_proc",None),getattr(self,"voip_parrot_play_proc",None)):
            if proc is not None and proc.poll() is None:
                try: proc.terminate()
                except Exception: pass
        t=getattr(self,"voip_parrot_thread",None)
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        was_running=self.voip_parrot_running
        self.voip_parrot_running=False
        self.voip_parrot_phase="idle"
        self.voip_parrot_proc=None
        self.voip_parrot_play_proc=None
        if hasattr(self,"voip_parrot_route_timer"):
            try: self.voip_parrot_route_timer.stop()
            except Exception: pass
        self._restore_voip_client_routes()
        # A VoIP client can recreate its Pulse/PipeWire streams when its device
        # changes. Re-check after the event loop had a chance to publish those
        # streams, so PC-User/Gateway always wins over an old Papagei route.
        QTimer.singleShot(250,lambda:self._route_voip_clients_for_mode(self._mode(),log_changes=False))
        QTimer.singleShot(1000,lambda:self._route_voip_clients_for_mode(self._mode(),log_changes=False))
        self._set_parrot_channel_commander(False,"VoIP-Papagei")
        self._cleanup_voip_parrot_temp()
        self.voip_parrot_status_text="Gestoppt" if was_running else "Bereit"
        if hasattr(self,"voip_parrot_start_btn"):
            self.voip_parrot_start_btn.setEnabled(True)
            self.voip_parrot_stop_btn.setEnabled(False)
        if was_running:
            self.log("VoIP-Papagei gestoppt.")

    @staticmethod
    def _voip_dbfs(data):
        if not data:
            return -120.0
        usable=len(data)-(len(data)%2)
        if usable<=0:
            return -120.0
        vals=array.array('h')
        vals.frombytes(data[:usable])
        if not vals:
            return -120.0
        rms=math.sqrt(sum(float(v)*float(v) for v in vals)/len(vals))
        return 20.0*math.log10(max(rms,1.0)/32768.0)

    def _write_voip_parrot_wav(self, raw):
        ensure_cfg()
        with wave.open(str(self.voip_parrot_temp_file),'wb') as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(48000); wf.writeframes(raw)

    def _voip_parrot_worker(self, cfg):
        """Continuous level-triggered recorder with prebuffer and echo guard."""
        bytes_per_second=48000*2
        chunk_bytes=4800  # 50 ms mono s16le
        pre_max=max(0,int(bytes_per_second*cfg["prebuffer_ms"]/1000))
        hang_s=max(0.1,cfg["hang_ms"]/1000.0)
        max_s=max(1,cfg["max_seconds"])
        threshold=float(cfg["threshold"])
        pre=bytearray()
        recording=False
        record=bytearray()
        started=0.0
        last_loud=0.0
        guard_until=0.0
        try:
            self.voip_parrot_proc=subprocess.Popen([
                "parec",get_audio_latency().parec_argument(),f"--device={cfg['source']}","--format=s16le","--rate=48000","--channels=1"
            ],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            while not self.voip_parrot_stop.is_set():
                data=self.voip_parrot_proc.stdout.read(chunk_bytes)
                if not data:
                    break
                now=time.monotonic()
                db=self._voip_dbfs(data)
                self.voip_parrot_dbfs=db
                loud=db>=threshold

                if now < guard_until or self.voip_parrot_phase in ("delay","playback"):
                    pre.clear()
                    continue

                if not recording:
                    if pre_max>0:
                        pre.extend(data)
                        if len(pre)>pre_max:
                            del pre[:len(pre)-pre_max]
                    if loud:
                        recording=True
                        started=now
                        last_loud=now
                        record=bytearray(pre)
                        record.extend(data)
                        pre.clear()
                        self.voip_parrot_phase="record"
                        self.voip_parrot_status_text="VoIP-Durchgang wird aufgenommen …"
                    continue

                record.extend(data)
                if loud:
                    last_loud=now
                elapsed=now-started
                end_by_silence=(now-last_loud)>=hang_s
                end_by_limit=elapsed>=max_s
                if not (end_by_silence or end_by_limit):
                    continue

                self.voip_parrot_last_seconds=min(elapsed,max_s)
                raw=bytes(record[:int(bytes_per_second*max_s)])
                recording=False
                record.clear(); pre.clear()
                if len(raw) < int(bytes_per_second*0.12):
                    self.voip_parrot_phase="listen"
                    self.voip_parrot_status_text="Zu kurzer Durchgang verworfen – lauscht weiter …"
                    continue
                self._write_voip_parrot_wav(raw)
                if end_by_limit:
                    self.voip_parrot_status_text=f"Maximale Sprechzeit {max_s} s erreicht – Rückgabe folgt …"
                else:
                    self.voip_parrot_status_text="Sprachende erkannt – Rückgabe folgt …"
                self.voip_parrot_phase="delay"
                if self.voip_parrot_stop.wait(cfg["delay_ms"]/1000.0):
                    break
                self.voip_parrot_phase="playback"
                self.voip_parrot_status_text=f"Wiedergabe ins VoIP ({self.voip_parrot_last_seconds:.1f} s) …"
                if cfg.get("commander"):
                    self._set_parrot_channel_commander(True,"VoIP-Papagei")
                # Route only the temporary papagei playback into the dedicated
                # virtual VoIP sink.  Never change the system default sink: the
                # user's normal PC/VoIP audio routing must remain untouched.
                play_env=os.environ.copy()
                play_env["PULSE_SINK"]="funkgateway_voip_parrot"
                self.voip_parrot_play_proc=subprocess.Popen([
                    "paplay",get_audio_latency().pacat_argument(),"--device=funkgateway_voip_parrot",str(self.voip_parrot_temp_file)
                ],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,env=play_env)

                # PipeWire/PulseAudio compatibility fallback: some setups ignore
                # paplay --device/PULSE_SINK and initially attach the stream to
                # the default sink.  Move only this paplay process' sink-input.
                # No global/default sink is modified, so after playback/stop the
                # original routing is automatically unchanged.
                try:
                    self._force_voip_parrot_playback_sink(self.voip_parrot_play_proc.pid)
                except Exception as e:
                    try: self.log(f"VoIP-Papagei: Routing-Fallback fehlgeschlagen: {e}")
                    except Exception: pass

                while self.voip_parrot_play_proc.poll() is None and not self.voip_parrot_stop.wait(0.05):
                    pass
                if self.voip_parrot_stop.is_set():
                    try: self.voip_parrot_play_proc.terminate()
                    except Exception: pass
                    break
                if cfg.get("commander"):
                    self._set_parrot_channel_commander(False,"VoIP-Papagei")
                self._cleanup_voip_parrot_temp()
                guard_until=time.monotonic()+cfg["guard_ms"]/1000.0
                self.voip_parrot_phase="listen"
                self.voip_parrot_status_text=f"Rückgabe beendet ({self.voip_parrot_last_seconds:.1f} s) – lauscht weiter …"
        except Exception as e:
            try: self.log(f"VoIP-Papagei Fehler: {e}")
            except Exception: pass
            self.voip_parrot_status_text=f"Fehler: {e} – Papagei gestoppt, Start erneut möglich."
        finally:
            for proc in (getattr(self,"voip_parrot_proc",None),getattr(self,"voip_parrot_play_proc",None)):
                if proc is not None and proc.poll() is None:
                    try: proc.terminate()
                    except Exception: pass
            self.voip_parrot_proc=None
            self.voip_parrot_play_proc=None
            if cfg.get("commander"):
                self._set_parrot_channel_commander(False,"VoIP-Papagei")
            self._cleanup_voip_parrot_temp()
            self.voip_parrot_running=False
            self.voip_parrot_phase="idle"
            self.voip_parrot_dbfs=-120.0


    @staticmethod
    def _voip_stream_text(stream):
        return " ".join(str(stream.get(k,"") or "") for k in (
            "app","binary","media","role","node","target"
        )).lower()

    def _is_supported_voip_stream(self, stream):
        """Return True for known voice clients or generic phone-role streams.

        Routing is intentionally based on PipeWire/Pulse stream properties, not
        numeric IDs.  This covers native Linux clients and Wine/compatibility
        clients as long as they expose a normal Pulse/PipeWire stream.
        """
        text=self._voip_stream_text(stream)
        known=(
            "teamspeak","ts3client","mumble","teamtalk","tt5","zello",
            "discord","vesktop","webcord","revolt","linphone","jami",
            "skype","zoom","element","signal-desktop","telegram",
            "frn","freeradionetwork"
        )
        if any(x in text for x in known):
            return True
        role=str(stream.get("role","") or "").lower()
        # Many voice clients expose media.role=phone even when their process
        # name is wrapped by Wine/Electron.  Exclude FunkGateway's own helper
        # streams so they can never route back into themselves.
        own=("funkgateway","pacat","parec","paplay","easyeffects")
        return role in ("phone","communication","communications") and not any(x in text for x in own)

    def _read_source_outputs(self):
        """Return active Pulse/PipeWire capture streams with routing metadata."""
        try:
            out=subprocess.check_output(["env","LC_ALL=C","pactl","list","source-outputs"],text=True,stderr=subprocess.DEVNULL)
        except Exception:
            return []
        streams=[]; current=None
        for raw in out.splitlines():
            line=raw.strip()
            if line.startswith("Source Output #") or line.startswith("Quell-Ausgabe #"):
                if current: streams.append(current)
                current={"id":line.split("#",1)[1].strip(),"source":"","app":"","binary":"","media":"","role":"","node":"","target":"","mute":False}
            elif current is not None:
                low=line.lower()
                if line.startswith("Source:") or line.startswith("Quelle:"):
                    current["source"]=line.split(":",1)[1].strip()
                elif 'application.name = ' in line:
                    current["app"]=line.split("=",1)[1].strip().strip('"')
                elif 'application.process.binary = ' in line:
                    current["binary"]=line.split("=",1)[1].strip().strip('"')
                elif 'media.name = ' in line:
                    current["media"]=line.split("=",1)[1].strip().strip('"')
                elif 'media.role = ' in line:
                    current["role"]=line.split("=",1)[1].strip().strip('"')
                elif 'node.name = ' in line:
                    current["node"]=line.split("=",1)[1].strip().strip('"')
                elif 'target.object = ' in line:
                    current["target"]=line.split("=",1)[1].strip().strip('"')
                elif line.startswith("Mute:") or line.startswith("Stumm:"):
                    current["mute"]=line.split(":",1)[1].strip().lower() in ("yes","ja")
        if current: streams.append(current)
        return streams

    def _sink_name_to_id(self, name):
        return self._audio_device_name_to_id(name, "sinks")

    def _audio_device_name_to_id(self, name, device_type):
        """Resolve a current audio device with one bounded query."""
        if not name or device_type not in ("sinks", "sources"):
            return ""

        try:
            out = subprocess.check_output(
                ["pactl", "list", "short", device_type],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=0.5,
            )

            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1] == name:
                    return parts[0]

        except Exception:
            pass

        return ""

    def _source_name_to_id(self, name):
        return self._audio_device_name_to_id(name, "sources")


    def _pactl_default_device(self, kind):
        """Return the current Pulse/PipeWire default sink or source name."""
        if shutil.which("pactl") is None:
            return ""
        cmd=["pactl",f"get-default-{kind}"]
        try:
            out=subprocess.check_output(cmd,text=True,stderr=subprocess.DEVNULL,timeout=1.5).strip()
            if out:
                return out
        except Exception:
            pass
        try:
            info=subprocess.check_output(["pactl","info"],text=True,stderr=subprocess.DEVNULL,timeout=1.5)
            labels={"sink":("Default Sink:","Standard-Ziel:"),"source":("Default Source:","Standard-Quelle:")}
            for line in info.splitlines():
                for label in labels.get(kind,()):
                    if line.strip().startswith(label):
                        return line.split(":",1)[1].strip()
        except Exception:
            pass
        return ""

    def _mode_voip_targets(self, mode=None):
        """Return desired playback/capture targets for supported VoIP apps.

        PC-User and Funk-Papagei use the desktop defaults. In Funk-Papagei
        supported VoIP playback is additionally hard-muted by the RF isolation
        guard, so platform audio cannot be mixed into a Papagei/Beacon/ACK RF
        transmission. Funk-Gateway uses the radio bridge devices. VoIP-Papagei
        uses its isolated echo devices.
        """
        mode=mode or self._mode()
        if mode=="gateway":
            return "funkgateway_tx", "funkgateway_rx_source"
        if mode=="voip_parrot":
            return "funkgateway_voip_parrot_rx", "funkgateway_voip_parrot_source"
        return self._pactl_default_device("sink"), self._pactl_default_device("source")

    def _route_voip_clients_for_mode(self, mode=None, log_changes=True):
        """Keep supported VoIP clients on the devices required by the mode.

        Routing is property-based and therefore independent of numeric
        PipeWire/Pulse IDs. Missing virtual devices are simply skipped until
        they exist; the next watchdog tick or mode/start action retries them.
        """
        if getattr(self, "_restore_transmission_blocked", False):
            return

        self._invalidate_voip_roger_routes()
        if shutil.which("pactl") is None:
            return 0
        mode=mode or self._mode()
        target_sink,target_source=self._mode_voip_targets(mode)
        sink_id=self._sink_name_to_id(target_sink) if target_sink else ""
        source_id=self._source_name_to_id(target_source) if target_source else ""
        changed=0

        if sink_id:
            for stream in self._read_sink_inputs():
                if not self._is_supported_voip_stream(stream):
                    continue
                if str(stream.get("sink",""))==str(sink_id):
                    continue
                sid=str(stream.get("id","") or "")
                if not sid:
                    continue
                try:
                    subprocess.run(["pactl","move-sink-input",sid,target_sink],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1.5)
                    changed+=1
                    if log_changes:
                        name=stream.get("app") or stream.get("binary") or "VoIP-Client"
                        self.log(f"Modus-Routing RX: {name} (Stream {sid}) -> {target_sink}")
                except Exception as e:
                    if log_changes:
                        self.log(f"Modus-Routing RX fehlgeschlagen (Stream {sid}): {e}")

        if source_id:
            for stream in self._read_source_outputs():
                if not self._is_supported_voip_stream(stream):
                    continue
                if str(stream.get("source",""))==str(source_id):
                    continue
                sid=str(stream.get("id","") or "")
                if not sid:
                    continue
                try:
                    subprocess.run(["pactl","move-source-output",sid,target_source],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1.5)
                    changed+=1
                    if log_changes:
                        name=stream.get("app") or stream.get("binary") or "VoIP-Client"
                        self.log(f"Modus-Routing TX: {name} (Stream {sid}) -> {target_source}")
                except Exception as e:
                    if log_changes:
                        self.log(f"Modus-Routing TX fehlgeschlagen (Stream {sid}): {e}")
        return changed

    def _route_voip_clients_to_parrot_rx(self):
        """Route supported clients both directions while VoIP-Papagei is active.

        Playback streams are moved to FunkGateway_VoIP_Parrot_RX and capture
        streams to FunkGateway_VoIP_Parrot_Input.  Test 16 deliberately does
        *not* restore historical numeric stream IDs on stop: the central mode
        router is authoritative and always routes the still-live VoIP streams
        to the destination required by the newly active operating mode.  This
        prevents a stale Papagei route from winning after a mode change.
        """
        self._invalidate_voip_roger_routes()
        if (not self._is_voip_parrot_mode() or not self.voip_parrot_auto_route.isChecked()
                or shutil.which("pactl") is None):
            return
        target_sink="funkgateway_voip_parrot_rx"
        target_source="funkgateway_voip_parrot_source"
        target_sink_id=self._sink_name_to_id(target_sink)
        target_source_id=self._source_name_to_id(target_source)
        if not target_sink_id or not target_source_id:
            return
        # RX: VoIP client playback -> dedicated parrot RX sink.
        for stream in self._read_sink_inputs():
            sid=str(stream.get("id","") or "")
            if not sid or not self._is_supported_voip_stream(stream):
                continue
            current=str(stream.get("sink","") or "")
            if current==str(target_sink_id):
                continue
            try:
                subprocess.run(["pactl","move-sink-input",sid,target_sink],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1.5)
                name=stream.get("app") or stream.get("binary") or "VoIP-Client"
                self.log(f"VoIP-Papagei Routing RX: {name} (Stream {sid}) -> {target_sink}")
            except Exception as e:
                self.log(f"VoIP-Papagei Routing RX fehlgeschlagen (Stream {sid}): {e}")

        # TX: dedicated parrot virtual microphone -> VoIP client capture.
        for stream in self._read_source_outputs():
            sid=str(stream.get("id","") or "")
            if not sid or not self._is_supported_voip_stream(stream):
                continue
            current=str(stream.get("source","") or "")
            if current==str(target_source_id):
                continue
            try:
                subprocess.run(["pactl","move-source-output",sid,target_source],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1.5)
                name=stream.get("app") or stream.get("binary") or "VoIP-Client"
                self.log(f"VoIP-Papagei Routing TX: {name} (Stream {sid}) -> {target_source}")
            except Exception as e:
                self.log(f"VoIP-Papagei Routing TX fehlgeschlagen (Stream {sid}): {e}")

    def _restore_voip_client_routes(self):
        """Compatibility hook: restore by *mode*, never by stale stream IDs.

        Older test builds remembered the numeric sink/source IDs seen when the
        VoIP-Papagei started.  That is fragile when TeamSpeak/Mumble reconnect
        or the operating mode changes.  Test 16 makes the active operating mode
        the single source of truth and resolves current default/virtual device
        names afresh.
        """
        self._invalidate_voip_roger_routes()
        self._voip_saved_sink_routes={}
        self._voip_saved_source_routes={}
        try:
            self._route_voip_clients_for_mode(self._mode(), log_changes=False)
        except Exception as e:
            try: self.log(f"Modus-Routing Wiederherstellung fehlgeschlagen: {e}")
            except Exception: pass

    def _set_parrot_channel_commander(self, active, source="Papagei"):
        """Thread-safe request to toggle TeamSpeak Channel Commander for papagei playback."""
        try:
            self.parrotCommanderRequested.emit(bool(active), str(source))
        except Exception as e:
            try: self.log(f"Channel Commander {source}: Signalfehler: {e}")
            except Exception: pass

    def _apply_parrot_channel_commander(self, active, source="Papagei"):
        """Runs on the Qt GUI thread via parrotCommanderRequested.

        Papagei playback owns Channel Commander for the complete playback
        interval.  Normal VOX/RX polling must not switch it off during a
        short quiet passage inside the returned audio.
        """
        try:
            wanted=bool(active)
            if wanted:
                self.parrot_commander_hold=True
                self.parrot_commander_hold_source=str(source)
            elif self.parrot_commander_hold_source in ("", str(source)):
                self.parrot_commander_hold=False
                self.parrot_commander_hold_source=""

            if not self.ts_enabled.isChecked():
                self.log(f"Channel Commander {source}: TeamSpeak-Integration ist nicht aktiviert.")
                return
            self._configure_teamspeak()
            self.ts_client.set_channel_commander(wanted)
            self.ts_commander_state=wanted
            self.ts_commander_wanted=wanted
            self.ts_commander_needs_sync=False
            self.log(f"TeamSpeak Channel Commander: {'EIN' if wanted else 'AUS'} ({source})")
        except Exception as e:
            self.log(f"Channel Commander {source}: {e}")

    def _force_voip_parrot_playback_sink(self, pid):
        """Move only the paplay stream for this playback to the VoIP parrot sink.

        This deliberately does *not* change the default sink or move unrelated
        application streams.  Therefore stopping the papagei leaves the user's
        original desktop/VoIP routing exactly as it was.
        """
        if not pid or shutil.which("pactl") is None:
            return
        deadline=time.monotonic()+1.2
        target="funkgateway_voip_parrot"
        while time.monotonic()<deadline and not self.voip_parrot_stop.is_set():
            try:
                cp=subprocess.run(["pactl","-f","json","list","sink-inputs"],
                                  capture_output=True,text=True,timeout=1.0)
                if cp.returncode==0 and cp.stdout.strip():
                    import json
                    rows=json.loads(cp.stdout)
                    for row in rows if isinstance(rows,list) else []:
                        props=row.get("properties") or {}
                        proc_id=str(props.get("application.process.id", ""))
                        if proc_id==str(pid):
                            idx=row.get("index")
                            if idx is not None:
                                subprocess.run(["pactl","move-sink-input",str(idx),target],
                                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1.0)
                                return
            except Exception:
                pass
            time.sleep(0.05)

    def _update_voip_parrot_ui(self):
        if not hasattr(self,"voip_parrot_status"):
            return
        self.voip_parrot_status.setText(self.voip_parrot_status_text)
        running=bool(self.voip_parrot_running)
        self.voip_parrot_start_btn.setEnabled(not running)
        self.voip_parrot_stop_btn.setEnabled(running)

    def build_pc_moderation(self):
        """Dedicated TeamSpeak moderation tab for PC mode."""
        w=QWidget()
        v=QVBoxLayout(w)

        title=QLabel(
            "<h2>TeamSpeak-Moderation</h2>"
            "<p>Manuelle Moderationswerkzeuge für den normalen PC-Benutzer. "
            "Es werden nur die Rechte verwendet, die dein TeamSpeak-Client bereits besitzt.</p>"
        )
        title.setWordWrap(True)
        v.addWidget(title)

        top=QHBoxLayout()

        left=QGroupBox("Benutzer")
        lf=QFormLayout(left)
        self.pc_mod_clients=QComboBox()
        self.pc_mod_poke_text=QLineEdit()
        self.pc_mod_poke_text.setPlaceholderText("Kurze Nachricht für Poke")
        poke_btn=QPushButton("Poke senden")
        poke_btn.clicked.connect(self.pc_moderation_poke)
        lf.addRow("Benutzer:",self.pc_mod_clients)
        lf.addRow("Poke:",self.pc_mod_poke_text)
        lf.addRow("",poke_btn)

        right=QGroupBox("Aktionen")
        rf=QFormLayout(right)
        self.pc_mod_channels=QComboBox()
        self.pc_mod_reason=QLineEdit()
        self.pc_mod_reason.setPlaceholderText("Optionaler Grund für Kick")

        move_btn=QPushButton("Benutzer verschieben")
        move_btn.clicked.connect(self.pc_moderation_move)
        kick_channel_btn=QPushButton("Aus Channel kicken")
        kick_channel_btn.clicked.connect(lambda: self.pc_moderation_kick(False))
        kick_server_btn=QPushButton("Vom Server kicken")
        kick_server_btn.clicked.connect(lambda: self.pc_moderation_kick(True))

        kick_row=QHBoxLayout()
        kick_row.addWidget(kick_channel_btn)
        kick_row.addWidget(kick_server_btn)

        rf.addRow("Ziel-Channel:",self.pc_mod_channels)
        rf.addRow("",move_btn)
        rf.addRow("Kick-Grund:",self.pc_mod_reason)
        rf.addRow("",kick_row)

        top.addWidget(left,1)
        top.addWidget(right,1)
        v.addLayout(top)

        refresh_mod=QPushButton("Benutzer und Channels neu laden")
        refresh_mod.clicked.connect(self.refresh_pc_moderation)
        v.addWidget(refresh_mod)

        self.pc_mod_status=QLabel(
            "Moderationsaktionen verwenden nur die Rechte deines normalen TeamSpeak-Clients."
        )
        self.pc_mod_status.setWordWrap(True)
        v.addWidget(self.pc_mod_status)

        mod_note=QLabel(
            "<b>Sicherheit:</b> Verschieben und Kick sind immer manuelle Aktionen. "
            "Channel-Kick und Server-Kick verlangen eine Bestätigung. "
            "FunkGateway bekommt dadurch keine zusätzlichen TeamSpeak-Rechte."
        )
        mod_note.setWordWrap(True)
        v.addWidget(mod_note)
        v.addStretch(1)

        self.tabs.addTab(w,"Moderation")

    def _mode(self):
        return self.operating_mode.currentData() if hasattr(self,"operating_mode") else "gateway"

    def _is_pc_mode(self):
        return self._mode()=="pc"

    def _is_voip_parrot_mode(self):
        return self._mode()=="voip_parrot"

    def _is_radio_parrot_mode(self):
        return self._mode()=="radio_parrot"

    def _needs_radio_stack(self):
        return self._mode() in ("gateway","radio_parrot")

    def _operating_mode_changed(self, *_args):
        if getattr(self, "_restore_transmission_blocked", False):
            self._apply_operating_mode_ui()
            self._apply_simple_widget_visibility()
            self.save_cfg()
            return

        self._invalidate_voip_roger_routes()
        mode=self._mode()
        # Remember whether this is a live Funk-Papagei -> Gateway transition.
        # The checkbox still contains the previous mode at this point because
        # it is synchronised immediately below.
        was_radio_parrot=bool(
            hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked()
            and mode!="radio_parrot"
        )
        radio_stack_was_running=bool(self.bridge or self.rx_detector)
        # Betriebsart ist maßgeblich: Funk-Papagei-Haken folgt ihr immer.
        if hasattr(self,"parrot_enabled"):
            wanted=(mode=="radio_parrot")
            if self.parrot_enabled.isChecked()!=wanted:
                self.parrot_enabled.blockSignals(True)
                self.parrot_enabled.setChecked(wanted)
                self.parrot_enabled.blockSignals(False)
                self._refresh_rx_forward_mute()
        if mode!="radio_parrot":
            self.parrot_pending_beacon=False
            self.parrot_beacon_free_since=None
            self._stop_parrot_capture()
            proc=getattr(self,"parrot_beacon_proc",None)
            if proc is not None and proc.poll() is None:
                try: proc.terminate()
                except Exception: pass
            self.parrot_beacon_proc=None
            self.parrot_beacon_in_progress=False
        else:
            # Test 17: operating_mode is authoritative even though the checkbox
            # was synchronized with blocked Qt signals above.  Arm the Papagei
            # runtime explicitly instead of relying on a later timer tick.
            self._set_tx_forward_muted(False)
            self._ensure_parrot_capture()
            self._sync_parrot_voip_playback_mute()

            # When switching from Funk-Gateway to Funk-Papagei an already
            # running RxActivityDetector may still be in its old 'active'
            # state.  In that case no new activity(True) edge would be emitted
            # for the Papagei. Restart the same detector object; all Qt signal
            # connections and configured thresholds stay intact.
            if self.rx_detector is not None:
                try:
                    if (hasattr(self,"rx_hw_port_enable") and self.rx_hw_port_enable.isChecked()
                            and hasattr(self,"rx_hw_port_restore") and self.rx_hw_port_restore.isChecked()):
                        self._apply_rx_hardware_port(log_result=False)
                    self._rx_rearm_in_progress=True
                    self.rx_detector.stop()
                    self.rx_was_active=False
                    self.rx_active_since=None
                    self.rx_detector.start()
                    QTimer.singleShot(500,lambda:setattr(self,"_rx_rearm_in_progress",False))
                    self._refresh_rx_forward_mute()
                    self.log("Papagei: RX-Erkennung beim Moduswechsel neu bewaffnet.")
                except Exception as e:
                    self.log(f"Papagei: RX-Erkennung konnte beim Moduswechsel nicht neu bewaffnet werden: {e}")
        if mode!="voip_parrot" and getattr(self,"voip_parrot_running",False):
            self.stop_voip_parrot()
        if mode in ("pc","voip_parrot"):
            if self.bridge or self.rx_detector or self.ptt:
                self.log("Betriebsart ohne Funk-HF gewählt: laufender Funk-Gateway-Betrieb wird beendet.")
                self.stop_gateway()
            # Defensive Trennung: auch verwaiste/alte PTT-Objekte sicher schließen.
            self._shutdown_ptt()
        # Route live VoIP clients immediately for the newly selected mode.
        # A zero-delay retry catches virtual devices that are created by the
        # mode/start action in the same event-loop turn.
        self._route_voip_clients_for_mode(mode)
        QTimer.singleShot(250,lambda m=mode:self._route_voip_clients_for_mode(m,log_changes=False))
        # Test 18: a running Funk-Papagei and Funk-Gateway use different audio
        # isolation states.  Rebuild the radio stack after a direct live switch
        # so VoIP -> RF cannot remain keyed but silent.  The helper waits until
        # any protected internal RF transmission has ended.
        if mode=="gateway" and was_radio_parrot and radio_stack_was_running:
            # DTMF *90# deliberately defers the expensive bridge rebuild until
            # its execution announcement has fully finished.  A manual UI
            # switch still rebuilds immediately.
            if not getattr(self,"dtmf_defer_gateway_reinit",False):
                QTimer.singleShot(0,self._restart_gateway_stack_after_parrot)
        self._apply_operating_mode_ui()
        self._apply_simple_widget_visibility()
        if mode=="voip_parrot" and hasattr(self,"voip_parrot_auto_route"):
            # 0.6.0: VoIP-Papagei is designed as a self-contained mode.  Enable
            # routing on entry so legacy configs with auto-routing disabled do
            # not silently leave TeamSpeak/Mumble/TeamTalk/Zello on old devices.
            if not self.voip_parrot_auto_route.isChecked():
                self.voip_parrot_auto_route.blockSignals(True)
                self.voip_parrot_auto_route.setChecked(True)
                self.voip_parrot_auto_route.blockSignals(False)
                self.log("VoIP-Papagei: Auto-Routing für RX und TX aktiviert.")
        if mode=="voip_parrot" and hasattr(self,"voip_parrot_enabled") and self.voip_parrot_enabled.isChecked() and not self.voip_parrot_running:
            QTimer.singleShot(0,self.start_voip_parrot)
        try: self.save_cfg()
        except Exception: pass

    def _set_form_field_visible(self, widget, visible):
        """Show/hide one form field together with its label, where possible."""
        if widget is None:
            return
        widget.setVisible(bool(visible))
        # Find the QFormLayout that owns this widget and hide its text label too.
        for form in self.findChildren(QFormLayout):
            try:
                label=form.labelForField(widget)
            except Exception:
                label=None
            if label is not None:
                label.setVisible(bool(visible))

    def _apply_simple_widget_visibility(self):
        """Hide expert tuning controls in simple gateway mode.

        Values remain active internally. New installations therefore use the
        tested defaults, while existing custom values are preserved and are
        never silently overwritten merely by switching views.
        """
        if self._is_pc_mode():
            return

        show_advanced=self._view_level_value()!="simple"

        # These are tuning/detail controls. The operator-facing core controls
        # on the same pages stay visible in simple mode.
        advanced_names=[
            # Audio tuning / routing details
            "threshold","hang","stream_combo","auto_route","stream_status",

            # PTT fine tuning; method/port/GPIO selection stays visible
            "invert","lead","tot",

            # RX/Roger fine tuning
            "rx_hysteresis","rx_min_signal","rx_ignore_after_roger",
            "roger_min_free","roger_cooldown","diagnostic_mode",
            "roger_delay","roger_freq","roger_wpm",

            # Callsign beacon timing details
            "id_record_seconds","id_wait_free","id_free_wait_ms",

            # Radio parrot timing/details
            "parrot_rx_prebuffer_ms","parrot_delay_ms","parrot_lead_ms",
            "parrot_return_guard","parrot_roger",
            "parrot_beacon_free_wait_ms","parrot_beacon_lead_ms",
            "parrot_beacon_tail_ms",

            # DTMF protocol timing – defaults are normally sufficient
            "dtmf_start_char","dtmf_end_char","dtmf_interdigit_ms",
            "dtmf_session_max_s","dtmf_release_ms",

            # DTMF AUTH/TOTP low-level timing/security knobs
            "dtmf_auth_prefix","dtmf_auth_logout_code","dtmf_auth_valid_s",
            "dtmf_auth_max_attempts","dtmf_auth_lockout_s",
            "dtmf_totp_digits","dtmf_totp_period","dtmf_totp_window",

            # DTMF ACK drain timing
            "dtmf_ack_tail_ms",

            # Integration tuning that normally does not need daily adjustment
            "voip_hf_voice_filter","ts_host","ts_port",
        ]

        for name in advanced_names:
            widget=getattr(self,name,None)
            if widget is not None:
                self._set_form_field_visible(widget,show_advanced)

    def _view_level_value(self):
        if hasattr(self,"view_level"):
            return str(self.view_level.currentData() or "full")
        return "developer" if hasattr(self,"advanced_ui") and self.advanced_ui.isChecked() else "simple"

    def _view_level_changed(self,*_args):
        level=self._view_level_value()
        if hasattr(self,"advanced_ui"):
            self.advanced_ui.blockSignals(True)
            self.advanced_ui.setChecked(level!="simple")
            self.advanced_ui.blockSignals(False)
        self._apply_operating_mode_ui()
        self._apply_simple_widget_visibility()
        self._apply_mumble_view_level()
        if CFG_FILE.exists():
            self.save_cfg()

    def _apply_mumble_view_level(self):
        panel=getattr(self,"mumble_native_panel",None)
        if panel is None:
            return
        level=self._view_level_value()
        tabs=panel.mumble_tabs
        # The frequently used native tools are available at all levels.
        # Identity management belongs to Full; advanced external
        # administration and Ice/SSH only to Developer.
        for i in range(tabs.count()):
            title=tabs.tabText(i)
            visible=(
                title not in ("Zertifikate","Erweitert") if level=="simple"
                else title!="Erweitert" if level=="full"
                else True
            )
            tabs.setTabVisible(i,visible)
        if not tabs.isTabVisible(tabs.currentIndex()):
            tabs.setCurrentIndex(0)

    def _advanced_ui_toggled(self, *_args):
        self._apply_operating_mode_ui()
        self._apply_simple_widget_visibility()
        try:
            self.save_cfg()
        except Exception:
            pass

    def _select_tab_by_title(self, title):
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == title:
                try:
                    if self.tabs.isTabVisible(i):
                        self.tabs.setCurrentIndex(i)
                    else:
                        self.tabs.setCurrentIndex(i)
                except AttributeError:
                    self.tabs.setCurrentIndex(i)
                return True
        return False

    def _update_setup_mode_content(self):
        if not hasattr(self,"setup_mode_note"):
            return
        mode=self._mode()
        if mode=="pc":
            self.setup_mode_note.setText("<b>PC-User:</b> Audio, TeamSpeak/ClientQuery, lokaler Mikrofontest, Channel Commander, Diagnose und Profile.")
            self.setup_wizard_note.setText("PC-Wizard: Willkommen → Audio → TeamSpeak → Papagei → Channel Commander → Test → Fertig")
        elif mode=="voip_parrot":
            self.setup_mode_note.setText("<b>VoIP-Papagei:</b> plattformunabhängiger VoIP-Echo-Betrieb mit getrenntem RX/TX-Audiopfad.")
            self.setup_wizard_note.setText("VoIP-Papagei-Wizard: Willkommen → Papagei → Fertig")
        elif mode=="radio_parrot":
            self.setup_mode_note.setText("<b>Funk-Papagei:</b> Funk-RX aufnehmen und über Funk zurücksenden; Audio/PTT/RX bleiben verfügbar.")
            self.setup_wizard_note.setText("Funk-Papagei-Wizard: Willkommen → Papagei → Fertig")
        else:
            self.setup_mode_note.setText("<b>Funk-Gateway:</b> vollständige Einrichtung für Audio, PTT, RX, VoIP, Rufzeichen, Papagei und DTMF.")
            self.setup_wizard_note.setText("Gateway-Wizard: Willkommen → Audio → PTT / Modem → RX-Erkennung → TeamSpeak / Mumble → Rufzeichen / Papagei / DTMF → Gesamttest → Fertig")
        pc_like=mode in ("pc","voip_parrot")
        if hasattr(self,"setup_pc_box"): self.setup_pc_box.setVisible(pc_like)
        if hasattr(self,"setup_gateway_box"): self.setup_gateway_box.setVisible(not pc_like)

    def _update_start_mode_view(self):
        """Adapt the Start page to the selected operating role."""
        if not hasattr(self,"start_mode_note"):
            return
        mode=self._mode()
        radio=mode in ("gateway","radio_parrot")
        self.funk_rx_big.setVisible(radio)
        self.tx_lbl.setVisible(radio)
        self.cos_lbl.setVisible(radio)
        self.status_ptt_caption.setVisible(radio)
        self.status_ptt.setVisible(radio)
        if mode=="pc":
            self.start_title.setText(f"<div style='font-size:24px;font-weight:700'>FunkGateway {VERSION}</div><div>PC-User / TeamSpeak</div>")
            self.start_mode_note.setText("Normaler PC-Audiobetrieb. Funk-PTT, COS und Funk-RX sind in diesem Modus vollständig deaktiviert.")
            self.gateway_state_big.setText("PC-USER\nAKTIV")
            self.start_controls_note.setText("Audioquelle, Mikrofon-Hardware-Port und TeamSpeak werden im Reiter PC / TeamSpeak eingerichtet.")
            self.meter.setFormat("PC-Audio %p %")
        elif mode=="voip_parrot":
            self.start_title.setText(f"<div style='font-size:24px;font-weight:700'>FunkGateway {VERSION}</div><div>VoIP-Papagei</div>")
            self.start_mode_note.setText("VoIP-Echo-Betrieb mit getrenntem RX- und TX-Pfad. Funkhardware und Funk-PTT bleiben deaktiviert.")
            self.gateway_state_big.setText("VOIP-PAPAGEI\n" + ("AKTIV" if getattr(self,"voip_parrot_running",False) else "BEREIT"))
            self.start_controls_note.setText("Start/Stop und Papagei-Parameter befinden sich im Reiter VoIP-Papagei.")
            self.meter.setFormat("VoIP-Audio %p %")
        elif mode=="radio_parrot":
            self.start_title.setText(f"<div style='font-size:24px;font-weight:700'>FunkGateway {VERSION}</div><div>Funk-Papagei</div>")
            self.start_mode_note.setText("Funkdurchgänge werden aufgenommen und anschließend wieder über Funk ausgesendet.")
            self.gateway_state_big.setText("FUNK-PAPAGEI\nBEREIT")
            self.start_controls_note.setText("Start, Stop und NOT-AUS bleiben oben erreichbar; Rufzeichen-Sofortsendung ist in diesem Modus ausgeblendet.")
            self.meter.setFormat("Funk-Audio %p %")
        else:
            self.start_title.setText(f"<div style='font-size:24px;font-weight:700'>FunkGateway {VERSION}</div><div>Funk-Gateway</div>")
            self.start_mode_note.setText("Vollständiger Gateway-Betrieb zwischen Funk und den aktivierten VoIP-Integrationen.")
            self._set_gateway_protection_display()
            self.start_controls_note.setText("Start, Stop, NOT-AUS und Rufzeichen bleiben oben unabhängig vom gewählten Reiter erreichbar.")
            self.meter.setFormat("Audio %p %")

    def _restart_gateway_stack_after_parrot(self):
        """Rebuild the live RF bridge after Funk-Papagei -> Funk-Gateway."""
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if self._mode()!="gateway":
            return
        busy=bool(
            self.tx
            or self.outgoing_audio_active
            or getattr(self,"rf_exclusive_active",False)
            or getattr(self,"protection_announcement_busy",False)
            or getattr(self,"parrot_playing",False)
            or getattr(self,"parrot_beacon_in_progress",False)
        )
        if busy:
            QTimer.singleShot(150,self._restart_gateway_stack_after_parrot)
            return
        if not (self.bridge or self.rx_detector):
            self._set_tx_forward_muted(False)
            self._route_voip_clients_for_mode("gateway",log_changes=False)
            return
        self.log("Funk-Papagei → Funk-Gateway: Audio-Bridge wird sauber neu initialisiert.")
        try:
            # stop_gateway() intentionally tears down the running RX detector.
            # Its parec worker can report EPIPE asynchronously for a brief
            # moment.  Mark this restart window as expected so it is not logged
            # as a real RX fault.
            self._rx_rearm_in_progress=True
            self.stop_gateway(preserve_dtmf=True)
            self.start_gateway()
            QTimer.singleShot(1200,lambda:setattr(self,"_rx_rearm_in_progress",False))
            self._set_tx_forward_muted(False)
            self._sync_parrot_voip_playback_mute()
            self._route_voip_clients_for_mode("gateway",log_changes=False)
            QTimer.singleShot(250,lambda:self._route_voip_clients_for_mode("gateway",log_changes=False))
            self.log("Funk-Papagei → Funk-Gateway: VoIP→Funk-Audioweg wieder aktiv.")
        except Exception as e:
            self.log(f"Funk-Papagei → Funk-Gateway: Neuinitialisierung fehlgeschlagen: {e}")

    def _apply_operating_mode_ui(self):
        mode=self._mode()
        self._apply_mumble_view_level()
        self._update_setup_mode_content()
        self._update_start_mode_view()
        if mode=="pc" and hasattr(self,"pc_hw_port"):
            self._refresh_pc_hardware_ports()
            if self.pc_hw_port_enable.isChecked() and self.pc_hw_port_restore.isChecked():
                self._apply_pc_hardware_port(log_result=False)
        advanced=self._view_level_value()!="simple"
        mode_tabs={
            "pc":{"Start","Einrichtung","PC / TeamSpeak","Moderation","Integrationen","Darstellung","Updates","Protokoll","Hilfe"},
            "voip_parrot":{"Start","Einrichtung","VoIP-Papagei","Integrationen","Darstellung","Updates","Protokoll","Hilfe"},
            "radio_parrot":{"Start","Einrichtung","Audio-Automatik","PTT / Modem","RX / Rogerbeep","Papagei","Integrationen","Darstellung","Updates","Protokoll","Hilfe"},
        }
        simple_gateway={"Start","Einrichtung","Audio-Automatik","PTT / Modem","RX / Rogerbeep","Rufzeichen","Papagei","DTMF","Integrationen","Darstellung","Updates","Protokoll","Hilfe"}
        for i in range(self.tabs.count()):
            title=self.tabs.tabText(i)
            if mode in mode_tabs:
                visible=title in mode_tabs[mode]
            else:
                visible=True if advanced else title in simple_gateway
                if title in {"PC / TeamSpeak","VoIP-Papagei","Moderation"}: visible=False
            try: self.tabs.setTabVisible(i,visible)
            except AttributeError: self.tabs.setTabEnabled(i,visible)

        radio=mode in ("gateway","radio_parrot")
        self.start_main_btn.setVisible(radio)
        self.stop_main_btn.setVisible(radio)
        self.emergency_main_btn.setVisible(radio)
        self.ident_main_btn.setVisible(mode=="gateway")
        labels={"pc":"PC-User","gateway":"Funk-Gateway","radio_parrot":"Funk-Papagei","voip_parrot":"VoIP-Papagei"}
        self.setWindowTitle(f"{APP_NAME} {VERSION} – {labels.get(mode,mode)}" + ((" – Erweiterte Ansicht") if mode=="gateway" and advanced else ""))
        if mode=="radio_parrot":
            self.start_main_btn.setText("Funk-Papagei starten")
            self.stop_main_btn.setText("Funk-Papagei stoppen")
        else:
            self.start_main_btn.setText("Gateway starten")
            self.stop_main_btn.setText("Gateway stoppen")
        preferred={"pc":"PC / TeamSpeak","voip_parrot":"VoIP-Papagei","radio_parrot":"Papagei","gateway":"Start"}.get(mode,"Start")
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i)==preferred:
                try:
                    if self.tabs.isTabVisible(i): self.tabs.setCurrentIndex(i)
                except AttributeError:
                    self.tabs.setCurrentIndex(i)
                break
        if mode=="pc" and hasattr(self,"pc_ts_status"):
            self.pc_ts_status.setText("PC-User aktiv – HF/PTT deaktiviert.")
            QTimer.singleShot(250,self.refresh_pc_moderation)
        if mode!="pc" and hasattr(self,"pc_ts_commander_manual"):
            self.ts_commander_wanted=False; self.ts_commander_needs_sync=True
        self._apply_mode_visual_identity()
        if mode=="pc":
            QTimer.singleShot(100,self._start_pc_mic_monitor)
        else:
            self._stop_pc_mic_monitor()
        self._sync_frn_global_ui()

    def _frn_status_changed(self, text):
        self._sync_frn_global_ui()
        self.update_start_status()

    def _native_mumble_connection_changed(self,connected):
        if not connected:
            self._native_mumble_speakers=[]
            self._native_mumble_last_channel=""
        self.update_start_status()

    def _native_mumble_speakers_changed(self,names):
        updated=[str(name) for name in (names or []) if str(name).strip()]
        if updated!=getattr(self,"_native_mumble_speakers",[]):
            self._native_mumble_speakers=updated
            self.update_start_status()

    def _native_mumble_channel_changed(self,channel):
        channel=str(channel or "")
        if channel!=getattr(self,"_native_mumble_last_channel",""):
            self._native_mumble_last_channel=channel
            self.update_start_status()

    def _sync_mumble_ptt_ui(self,*_args):
        if not hasattr(self,"mumble_ptt_top_btn"):
            return
        panel=getattr(self,"mumble_native_panel",None)
        mode=self._mode() if hasattr(self,"operating_mode") else "pc"
        enabled=bool(
            panel and panel.client.connected and panel.ptt_enabled.isChecked()
            and mode=="pc"
        )
        self.mumble_ptt_top_btn.setVisible(mode=="pc")
        self.mumble_ptt_top_btn.setEnabled(enabled)
        if not enabled and panel is not None:
            panel.set_mumble_ptt(False)

    def _sync_zello_ptt_ui(self,*_args):
        if not hasattr(self,"zello_ptt_top_btn"):
            return
        panel=getattr(self,"zello_panel",None)
        mode=self._mode() if hasattr(self,"operating_mode") else "pc"
        active=bool(panel and (panel._tx_wanted or panel._tx_stream_id is not None))
        self.zello_ptt_top_btn.setVisible(mode=="pc")
        self.zello_ptt_top_btn.setEnabled(bool(panel and panel.connected and panel.channel_online and mode=="pc"))
        self.zello_ptt_top_btn.setText("Zello TX AKTIV" if active else "Zello PTT")
        self.zello_ptt_top_btn.setStyleSheet("font-weight:bold;"+("background:#E58B22;color:black;" if active else ""))

    def _sync_frn_global_ui(self):
        if not hasattr(self,"frn_ptt_btn"):
            return
        mode=self._mode() if hasattr(self,"operating_mode") else "gateway"
        panel=getattr(self,"frn_panel",None)
        # Keine manuelle FRN-PTT im Gatewaybetrieb.
        manual=(mode=="pc")
        self.frn_ptt_btn.setVisible(manual)
        self._sync_mumble_ptt_ui()
        self._sync_zello_ptt_ui()
        if panel is not None:
            panel.set_gateway_mode(mode in ("gateway","radio_parrot"))
            self.frn_ptt_btn.setEnabled(manual and panel.connected and panel.audio_enabled.isChecked())
            self.frn_ptt_btn.setChecked(bool(panel.ptt_active))
            self.frn_ptt_btn.setText("FRN TX AKTIV" if panel.ptt_active else "FRN PTT")
            self.frn_ptt_btn.setStyleSheet("font-weight:bold;" + ("background:#D32F2F;color:white;" if panel.ptt_active else ""))

    def _frn_hotkey_status_changed(self,text):
        try:self.log("FRN Hotkey: "+str(text))
        except Exception:pass
        try:self.frn_panel.set_ptt_hotkey_status(text)
        except Exception:pass

    def _configure_frn_ptt_shortcut(self, sequence=None):
        if not hasattr(self,"frn_panel"): return
        text=str(sequence if sequence is not None else self.frn_panel.ptt_hotkey_text()).strip()
        scope=self.frn_panel.ptt_hotkey_scope_value() if hasattr(self.frn_panel,"ptt_hotkey_scope_value") else "local"

        if hasattr(self,"frn_local_hotkey"):
            self.frn_local_hotkey.set_hotkey("")
        if hasattr(self,"frn_modifier_watcher"):
            self.frn_modifier_watcher.set_key("")
        if hasattr(self,"frn_ptt_shortcut"):
            self.frn_ptt_shortcut.setKey(QKeySequence())
            self.frn_ptt_shortcut.setEnabled(False)

        if scope=="global":
            if hasattr(self,"frn_global_hotkey"):
                self.frn_global_hotkey.stop()
                self.frn_global_hotkey.set_hotkey(text)
                ok=self.frn_global_hotkey.start()
                if not ok and hasattr(self,"frn_local_hotkey"):
                    self.frn_local_hotkey.set_hotkey(text)
                    self.frn_panel.set_ptt_hotkey_status("systemweit nicht verfügbar – lokal aktiv")
            return

        if hasattr(self,"frn_global_hotkey"):
            self.frn_global_hotkey.stop()
            self.frn_global_hotkey.set_hotkey("")
        if hasattr(self,"frn_local_hotkey"):
            self.frn_local_hotkey.set_hotkey(text)
        self.frn_panel.set_ptt_hotkey_status("lokal aktiv" if text else "deaktiviert")

    def _frn_modifier_hotkey_pressed(self):
        panel=getattr(self,"frn_panel",None)
        if panel is None or self._mode()!="pc" or not panel.connected or not panel.audio_enabled.isChecked(): return
        mode,limit_on,seconds=panel.ptt_settings()
        if mode=="hold":
            panel.ptt(True)
            if panel.ptt_active and limit_on:
                self.frn_ptt_timer.start(max(1,int(seconds))*1000)
            self._sync_frn_global_ui()
        else:
            self._frn_ptt_hotkey_triggered()

    def _frn_modifier_hotkey_released(self):
        panel=getattr(self,"frn_panel",None)
        if panel is None or self._mode()!="pc": return
        mode,_,_=panel.ptt_settings()
        if mode=="hold":
            panel.ptt(False)
            self.frn_ptt_timer.stop()
            self._sync_frn_global_ui()

    def _frn_ptt_hotkey_triggered(self):
        panel=getattr(self,"frn_panel",None)
        if panel is None or self._mode()!="pc" or not panel.connected or not panel.audio_enabled.isChecked(): return
        panel.toggle_ptt()
        _mode,limit_on,seconds=panel.ptt_settings()
        if panel.ptt_active and limit_on: self.frn_ptt_timer.start(max(1,int(seconds))*1000)
        elif not panel.ptt_active: self.frn_ptt_timer.stop()
        self._sync_frn_global_ui()

    def _frn_ptt_pressed(self):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        panel=getattr(self,"frn_panel",None)
        if panel is None or self._mode()!="pc": return
        mode,limit_on,seconds=panel.ptt_settings()
        if mode=="hold": panel.ptt(True)
        else: panel.toggle_ptt()
        if panel.ptt_active and limit_on:
            self.frn_ptt_timer.start(max(1,int(seconds))*1000)
        elif not panel.ptt_active:
            self.frn_ptt_timer.stop()
        self._sync_frn_global_ui()

    def _frn_ptt_released(self):
        panel=getattr(self,"frn_panel",None)
        if panel is None or self._mode()!="pc": return
        mode,_,_=panel.ptt_settings()
        if mode=="hold":
            panel.ptt(False); self.frn_ptt_timer.stop(); self._sync_frn_global_ui()

    def _frn_ptt_timeout(self):
        panel=getattr(self,"frn_panel",None)
        if panel is not None and panel.ptt_active:
            panel.ptt(False,force=True)
            try: self.log("FRN PTT: maximale Sendedauer erreicht – automatisch auf RX geschaltet.")
            except Exception: pass
        self._sync_frn_global_ui()

    def _pc_commander_toggled(self, checked):
        if not self._is_pc_mode():
            return
        if checked and not self.ts_enabled.isChecked():
            self.ts_enabled.setChecked(True)
            self.log("PC / TeamSpeak: TeamSpeak-Modul für sprechabhängigen Channel Commander automatisch aktiviert.")
        # Der tatsächliche Sollzustand kommt aus client_flag_talking des eigenen TS-Clients.
        self.ts_commander_wanted=False
        self.ts_commander_needs_sync=True
        if hasattr(self,"pc_ts_status"):
            self.pc_ts_status.setText(
                "Channel Commander folgt jetzt dem eigenen Sprechstatus."
                if checked else "Automatischer Channel Commander ausgeschaltet."
            )

    def _pc_selected_client(self):
        data=self.pc_mod_clients.currentData() if hasattr(self,"pc_mod_clients") else None
        return data if isinstance(data,dict) else None

    def refresh_pc_moderation(self):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not self._is_pc_mode() or not hasattr(self,"pc_mod_clients"):
            return
        if not self.ts_enabled.isChecked():
            self.pc_mod_status.setText(
                "TeamSpeak-Integration ist ausgeschaltet. Für Moderation bitte TeamSpeak aktivieren."
            )
            return
        try:
            self._configure_teamspeak()
            old_client=self._pc_selected_client()
            old_clid=old_client.get("clid") if old_client else None
            old_cid=self.pc_mod_channels.currentData()

            clients=self.ts_client.clients(False)
            channels=self.ts_client.channels()

            self.pc_mod_clients.clear()
            for info in clients:
                suffix=" (du)" if info.get("is_self") else ""
                talking=" • spricht" if info.get("talking") else ""
                self.pc_mod_clients.addItem(
                    f'{info.get("nickname","?")}{suffix}{talking}', info
                )

            self.pc_mod_channels.clear()
            for cid,name in channels:
                self.pc_mod_channels.addItem(name,cid)

            if old_clid:
                for i in range(self.pc_mod_clients.count()):
                    d=self.pc_mod_clients.itemData(i)
                    if isinstance(d,dict) and d.get("clid")==old_clid:
                        self.pc_mod_clients.setCurrentIndex(i); break
            if old_cid:
                pos=self.pc_mod_channels.findData(old_cid)
                if pos>=0: self.pc_mod_channels.setCurrentIndex(pos)

            self.pc_mod_status.setText(
                f"Moderation bereit: {len(clients)} Benutzer, {len(channels)} Channels sichtbar."
            )
        except Exception as e:
            self.pc_mod_status.setText(f"Moderation nicht verfügbar: {e}")
            self.log(f"PC-Moderation: Liste konnte nicht geladen werden: {e}")

    def pc_moderation_poke(self):
        info=self._pc_selected_client()
        if not info:
            QMessageBox.warning(self,"Moderation","Bitte zuerst einen Benutzer auswählen.")
            return
        msg=self.pc_mod_poke_text.text().strip()
        if not msg:
            QMessageBox.warning(self,"Moderation","Bitte eine Poke-Nachricht eingeben.")
            return
        try:
            self._configure_teamspeak()
            self.ts_client.poke_client(int(info["clid"]),msg)
            self.pc_mod_status.setText(f'Poke an {info["nickname"]} gesendet.')
            self.log(f'PC-Moderation: Poke an {info["nickname"]} gesendet.')
        except Exception as e:
            QMessageBox.warning(self,"Moderation",f"Poke konnte nicht gesendet werden:\\n{e}")
            self.log(f"PC-Moderation Poke Fehler: {e}")

    def pc_moderation_move(self):
        info=self._pc_selected_client()
        cid=self.pc_mod_channels.currentData() if hasattr(self,"pc_mod_channels") else None
        if not info or not cid:
            QMessageBox.warning(self,"Moderation","Bitte Benutzer und Ziel-Channel auswählen.")
            return
        question=f'{info["nickname"]} nach „{self.pc_mod_channels.currentText()}“ verschieben?'
        if QMessageBox.question(
            self,"Benutzer verschieben",question,
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No
        ) != QMessageBox.Yes:
            return
        try:
            self._configure_teamspeak()
            self.ts_client.move_client(int(info["clid"]),int(cid))
            self.log(f'PC-Moderation: {info["nickname"]} nach {self.pc_mod_channels.currentText()} verschoben.')
            self.pc_mod_status.setText("Benutzer verschoben.")
            QTimer.singleShot(300,self.refresh_pc_moderation)
        except Exception as e:
            QMessageBox.warning(self,"Moderation",f"Verschieben fehlgeschlagen:\\n{e}")
            self.log(f"PC-Moderation Move Fehler: {e}")

    def pc_moderation_kick(self, from_server=False):
        info=self._pc_selected_client()
        if not info:
            QMessageBox.warning(self,"Moderation","Bitte zuerst einen Benutzer auswählen.")
            return
        if info.get("is_self"):
            QMessageBox.warning(
                self,"Moderation",
                "Der eigene TeamSpeak-Client wird über diese Moderationsfunktion nicht gekickt."
            )
            return
        where="vom Server" if from_server else "aus dem Channel"
        reason=self.pc_mod_reason.text().strip()
        extra=f"\\nGrund: {reason}" if reason else ""
        if QMessageBox.question(
            self,"Kick bestätigen",
            f'{info["nickname"]} wirklich {where} kicken?{extra}',
            QMessageBox.Yes|QMessageBox.No,QMessageBox.No
        ) != QMessageBox.Yes:
            return
        try:
            self._configure_teamspeak()
            self.ts_client.kick_client(int(info["clid"]),bool(from_server),reason)
            self.log(f'PC-Moderation: {info["nickname"]} {where} gekickt.')
            self.pc_mod_status.setText(f'{info["nickname"]} {where} gekickt.')
            QTimer.singleShot(300,self.refresh_pc_moderation)
        except Exception as e:
            QMessageBox.warning(self,"Moderation",f"Kick fehlgeschlagen:\\n{e}")
            self.log(f"PC-Moderation Kick Fehler: {e}")

    def _pactl_default(self, kind):
        """Return current PulseAudio/PipeWire default source or sink name."""
        cmd="get-default-source" if kind=="source" else "get-default-sink"
        try:
            r=subprocess.run(
                ["pactl",cmd],capture_output=True,text=True,timeout=3,check=False
            )
            if r.returncode==0:
                return r.stdout.strip()
        except Exception:
            pass
        return ""

    def _pactl_list_short(self, kind):
        """Return [(name, description)] for PulseAudio/PipeWire sources/sinks."""
        obj="sources" if kind=="source" else "sinks"
        result=[]
        try:
            r=subprocess.run(
                ["pactl","list","short",obj],
                capture_output=True,text=True,timeout=4,check=False
            )
            if r.returncode!=0:
                return result
            for line in r.stdout.splitlines():
                parts=line.split("\t")
                if len(parts)>=2:
                    name=parts[1].strip()
                    if name:
                        result.append((name,name))
        except Exception:
            pass
        return result

    def _stop_pc_mic_monitor(self):
        """Stop the lightweight PC microphone activity monitor."""
        self.pc_mic_monitor_stop.set()
        proc=getattr(self,"pc_mic_monitor_proc",None)
        if proc is not None and proc.poll() is None:
            try: proc.terminate()
            except Exception: pass
        self.pc_mic_monitor_proc=None
        self.pc_mic_monitor_source=None
        self.pc_mic_active=False
        self.pc_mic_dbfs=-120.0

    def _start_pc_mic_monitor(self):
        """Monitor the selected PC microphone without taking exclusive control.

        PulseAudio/PipeWire allows parec and TeamSpeak to read the same source.
        The monitor is display-only: it never changes routing or volume.
        """
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not self._is_pc_mode() or not hasattr(self,"pc_parrot_input"):
            self._stop_pc_mic_monitor(); return
        source=self.pc_parrot_input.currentData()
        if not source or shutil.which("parec") is None:
            self._stop_pc_mic_monitor(); return
        if (getattr(self,"pc_mic_monitor_source",None)==source
                and getattr(self,"pc_mic_monitor_proc",None) is not None
                and self.pc_mic_monitor_proc.poll() is None):
            return
        self._stop_pc_mic_monitor()
        self.pc_mic_monitor_stop=threading.Event()
        try:
            proc=subprocess.Popen([
                "parec",get_audio_latency().parec_argument(),f"--device={source}","--raw","--format=s16le",
                "--rate=16000","--channels=1"
            ],stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        except Exception as e:
            self.log(f"PC-Mikrofon-Livestatus konnte nicht gestartet werden: {e}")
            return
        self.pc_mic_monitor_proc=proc
        self.pc_mic_monitor_source=source
        stop_event=self.pc_mic_monitor_stop

        def worker():
            import array as _array
            while not stop_event.is_set() and proc.poll() is None:
                try:
                    data=proc.stdout.read(3200) if proc.stdout else b""
                except Exception:
                    break
                if not data:
                    break
                samples=_array.array("h")
                try: samples.frombytes(data)
                except Exception: continue
                if not samples:
                    continue
                rms=(sum(int(x)*int(x) for x in samples)/len(samples))**0.5
                db=-120.0 if rms <= 0 else 20.0*math.log10(rms/32768.0)
                self.pc_mic_dbfs=db
                # Display threshold only. TeamSpeak self_talking is ORed in below.
                self.pc_mic_active=db >= -32.0
            if getattr(self,"pc_mic_monitor_proc",None) is proc:
                self.pc_mic_monitor_proc=None
                self.pc_mic_active=False
                self.pc_mic_dbfs=-120.0
        self.pc_mic_monitor_thread=threading.Thread(target=worker,daemon=True)
        self.pc_mic_monitor_thread.start()

    def _pc_audio_input_changed(self, *_args):
        """Refresh PC input routing and restart the live meter for the new source."""
        self._refresh_pc_hardware_ports()
        if self._is_pc_mode():
            self._stop_pc_mic_monitor()
            QTimer.singleShot(80,self._start_pc_mic_monitor)
        try:
            self.save_cfg()
        except Exception:
            pass

    def refresh_pc_audio_devices(self):
        """Populate PC-Papagei devices from PulseAudio/PipeWire, not raw ALSA.

        This allows TeamSpeak and FunkGateway to share the normal desktop
        audio devices without competing for exclusive ALSA hardware access.
        """
        if not hasattr(self,"pc_parrot_input"):
            return

        wanted_in=self.pc_parrot_input.currentData()
        wanted_out=self.pc_parrot_output.currentData()

        self.pc_parrot_input.clear()
        self.pc_parrot_output.clear()

        if shutil.which("pactl") is None or shutil.which("parec") is None or shutil.which("paplay") is None:
            self.pc_parrot_input.addItem("PulseAudio/PipeWire-Werkzeuge fehlen",None)
            self.pc_parrot_output.addItem("PulseAudio/PipeWire-Werkzeuge fehlen",None)
            self.pc_parrot_start.setEnabled(False)
            self.pc_parrot_status.setText(
                "Für den PC-Papagei werden pactl, parec und paplay benötigt."
            )
            return

        default_source=self._pactl_default("source")
        default_sink=self._pactl_default("sink")

        if default_source:
            self.pc_parrot_input.addItem(
                f"Systemstandard – {default_source}", default_source
            )
        if default_sink:
            self.pc_parrot_output.addItem(
                f"Systemstandard – {default_sink}", default_sink
            )

        seen=set()
        if default_source:
            seen.add(default_source)
        for name,_desc in self._pactl_list_short("source"):
            if name in seen:
                continue
            self.pc_parrot_input.addItem(name,name)
            seen.add(name)

        seen=set()
        if default_sink:
            seen.add(default_sink)
        for name,_desc in self._pactl_list_short("sink"):
            if name in seen:
                continue
            self.pc_parrot_output.addItem(name,name)
            seen.add(name)

        for combo,wanted in ((self.pc_parrot_input,wanted_in),(self.pc_parrot_output,wanted_out)):
            if wanted:
                pos=combo.findData(wanted)
                if pos>=0:
                    combo.setCurrentIndex(pos)

        ok=self.pc_parrot_input.count()>0 and self.pc_parrot_output.count()>0
        self.pc_parrot_start.setEnabled(ok)
        if ok:
            self.pc_parrot_status.setText(
                "Bereit – verwendet PulseAudio/PipeWire und kann das Desktop-Audio mit TeamSpeak teilen."
            )
        else:
            self.pc_parrot_status.setText("Keine passenden PulseAudio/PipeWire-Geräte gefunden.")
        if hasattr(self,"pc_hw_port"):
            self._refresh_pc_hardware_ports()
            if self._is_pc_mode() and self.pc_hw_port_enable.isChecked() and self.pc_hw_port_restore.isChecked():
                self._apply_pc_hardware_port(log_result=False)

    def start_pc_parrot(self):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not self._is_pc_mode():
            return

        if hasattr(self,"pc_hw_port_enable") and self.pc_hw_port_enable.isChecked():
            self._apply_pc_hardware_port(log_result=False)
        source=self.pc_parrot_input.currentData()
        sink=self.pc_parrot_output.currentData()
        if not source or not sink:
            QMessageBox.warning(
                self,"PC-Papagei",
                "Bitte Mikrofon und Wiedergabegerät auswählen."
            )
            return

        seconds=int(self.pc_parrot_seconds.value())
        self.pc_parrot_file=CFG_DIR / "pc-papagei.wav"
        try:
            if self.pc_parrot_file.exists():
                self.pc_parrot_file.unlink()
        except Exception:
            pass

        cmd=[
            "parec",
            get_audio_latency().parec_argument(),
            f"--device={source}",
            "--file-format=wav",
            "--rate=48000",
            "--channels=1",
            str(self.pc_parrot_file),
        ]
        try:
            self.pc_parrot_proc=subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True
            )
            self.pc_parrot_output_device=str(sink)
            self.pc_parrot_running=True
            self.pc_parrot_phase="record"
            self.pc_parrot_start.setEnabled(False)
            self.pc_parrot_stop.setEnabled(True)
            self.pc_parrot_status.setText(f"Aufnahme läuft … {seconds} s")
            self.log(
                f"PC-Papagei: Aufnahme über PulseAudio/PipeWire gestartet "
                f"({seconds} s, Quelle {source})."
            )
            QTimer.singleShot(seconds*1000,self._finish_pc_parrot_recording)
        except Exception as e:
            self.pc_parrot_status.setText(f"Aufnahmefehler: {e}")
            self.log(f"PC-Papagei: Aufnahme konnte nicht gestartet werden: {e}")
            self._reset_pc_parrot_ui()

    def _finish_pc_parrot_recording(self):
        if not getattr(self,"pc_parrot_running",False) or getattr(self,"pc_parrot_phase","")!="record":
            return

        proc=getattr(self,"pc_parrot_proc",None)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        if not getattr(self,"pc_parrot_file",None) or not self.pc_parrot_file.exists():
            err=""
            try:
                err=(proc.stderr.read() or "").strip() if proc and proc.stderr else ""
            except Exception:
                pass
            self.pc_parrot_status.setText("Keine Aufnahme erzeugt.")
            self.log("PC-Papagei: Keine WAV-Aufnahme erzeugt." + (f" {err}" if err else ""))
            self._reset_pc_parrot_ui()
            return

        try:
            if self.pc_parrot_file.stat().st_size < 128:
                self.pc_parrot_status.setText("Aufnahme war leer.")
                self.log("PC-Papagei: Aufnahme war leer.")
                self._reset_pc_parrot_ui()
                return
        except Exception:
            pass

        self.pc_parrot_phase="play"
        self.pc_parrot_status.setText("Aufnahme beendet – Wiedergabe läuft …")
        self.log("PC-Papagei: Aufnahme beendet; Wiedergabe startet jetzt.")

        try:
            self.pc_parrot_proc=subprocess.Popen(
                [
                    "paplay",
                    get_audio_latency().pacat_argument(),
                    f"--device={self.pc_parrot_output_device}",
                    str(self.pc_parrot_file),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True
            )
            self.pc_parrot_poll_timer=QTimer(self)
            self.pc_parrot_poll_timer.timeout.connect(self._poll_pc_parrot_playback)
            self.pc_parrot_poll_timer.start(100)
        except Exception as e:
            self.pc_parrot_status.setText(f"Wiedergabefehler: {e}")
            self.log(f"PC-Papagei: Wiedergabe konnte nicht gestartet werden: {e}")
            self._reset_pc_parrot_ui()

    def _poll_pc_parrot_playback(self):
        proc=getattr(self,"pc_parrot_proc",None)
        if proc is None or proc.poll() is None:
            return
        if hasattr(self,"pc_parrot_poll_timer"):
            self.pc_parrot_poll_timer.stop()

        if proc.returncode==0:
            self.log("PC-Papagei: Wiedergabe beendet.")
            self.pc_parrot_status.setText("Papagei-Test beendet.")
        else:
            err=""
            try:
                err=(proc.stderr.read() or "").strip() if proc.stderr else ""
            except Exception:
                pass
            self.log(
                f"PC-Papagei: paplay beendet mit Code {proc.returncode}"
                + (f": {err}" if err else "")
            )
            self.pc_parrot_status.setText(
                "Wiedergabe fehlgeschlagen." + (f" {err}" if err else "")
            )
        self._reset_pc_parrot_ui()

    def stop_pc_parrot(self):
        proc=getattr(self,"pc_parrot_proc",None)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if hasattr(self,"pc_parrot_poll_timer"):
            try:
                self.pc_parrot_poll_timer.stop()
            except Exception:
                pass
        if getattr(self,"pc_parrot_running",False):
            self.log("PC-Papagei: manuell gestoppt.")
        self.pc_parrot_status.setText("Papagei gestoppt.")
        self._reset_pc_parrot_ui()

    def _reset_pc_parrot_ui(self):
        self.pc_parrot_running=False
        self.pc_parrot_phase=""
        self.pc_parrot_proc=None
        self.pc_parrot_start.setEnabled(True)
        self.pc_parrot_stop.setEnabled(False)

    def build_integrations(self):
        """Build optional VoIP integrations in tidy sub-tabs.

        The main navigation stays compact even when more integrations are added.
        Each integration gets its own page, while the Overview page keeps only
        the important on/off switches and a short explanation.
        """
        w=QWidget(); v=QVBoxLayout(w)
        integration_tabs=QTabWidget()
        v.addWidget(integration_tabs)

        # --- Übersicht -----------------------------------------------------
        overview=QWidget(); of=QFormLayout(overview)
        self.ts_enabled=QCheckBox("TeamSpeak-Modul aktiv")
        self.ts_enabled.setToolTip(
            "Schaltet nur die zusätzlichen TeamSpeak-Funktionen ein. "
            "Der normale FunkGateway-Betrieb funktioniert auch ohne dieses Modul."
        )
        self.mumble_enabled=QCheckBox("Mumble-Modul aktiv")
        self.mumble_enabled.setToolTip(
            "Aktiviert die lokale Mumble-Erkennung und Sprecheranzeige. "
            "Ice ist dafür nicht erforderlich."
        )
        self.voip_hf_voice_filter=QCheckBox("Nur bestätigte VoIP-Sprache auf HF senden")
        self.voip_hf_voice_filter.setChecked(True)
        self.voip_hf_voice_filter.setToolTip(
            "Empfohlen: Wenn am FunkGateway_TX ausschließlich TeamSpeak/Mumble hängen, "
            "wird PTT nur bei einem tatsächlich gemeldeten Sprecher freigegeben. "
            "Lokale Hinweis-, Channel- und Systemtöne lösen dann keine HF-Aussendung aus."
        )
        mumble_hint=QLabel(
            "Mumble arbeitet lokal ohne Server-Adminrechte. Erweiterte Serversteuerung "
            "(Channel-Liste/Störungsraum) kann optional über Ice aktiviert werden."
        )
        mumble_hint.setWordWrap(True)
        general_hint=QLabel(
            "Integrationen sind Zusatzmodule. Sie dürfen Audio, PTT, RX/TX und die "
            "Schutzfunktionen des FunkGateways nicht blockieren. Mehrere Module "
            "können später gleichzeitig aktiv sein."
        )
        general_hint.setWordWrap(True)
        of.addRow(self.ts_enabled)
        of.addRow(self.mumble_enabled)
        of.addRow(self.voip_hf_voice_filter)
        filter_hint=QLabel(
            "Der HF-Sprachfilter prüft bei beginnendem TX-Audio live, ob TeamSpeak oder "
            "Mumble tatsächlich einen Sprecher meldet. Reine Client-/Hinweistöne werden "
            "nicht ausgesendet. Andere Programme bleiben unbeeinflusst, sobald am "
            "FunkGateway_TX ein Nicht-VoIP-Stream erkannt wird."
        )
        filter_hint.setWordWrap(True)
        of.addRow("",filter_hint)
        of.addRow("Mumble:",mumble_hint)
        of.addRow("",general_hint)
        integration_tabs.addTab(overview,"Übersicht")

        # --- FRN Native Alpha ----------------------------------------------
        self.frn_panel=FrnPanel(self)
        self.frn_ptt_shortcut=QShortcut(QKeySequence(),self)
        self.frn_ptt_shortcut.setEnabled(False)
        self.frn_local_hotkey=LocalPttHotkey(self)
        self.frn_local_hotkey.pressed.connect(self._frn_modifier_hotkey_pressed)
        self.frn_local_hotkey.released.connect(self._frn_modifier_hotkey_released)
        self.frn_modifier_watcher=ModifierHoldWatcher(self)
        self.frn_modifier_watcher.set_key("")
        self.frn_global_hotkey=GlobalPttHotkey(self)
        self.frn_global_hotkey.pressed.connect(self._frn_modifier_hotkey_pressed)
        self.frn_global_hotkey.released.connect(self._frn_modifier_hotkey_released)
        self.frn_global_hotkey.statusChanged.connect(self._frn_hotkey_status_changed)
        self.frn_panel.pttHotkeyChanged.connect(self._configure_frn_ptt_shortcut)
        self._configure_frn_ptt_shortcut(self.frn_panel.ptt_hotkey_text())
        self.frn_panel.statusChanged.connect(self._frn_status_changed)
        self.frn_panel.connectedChanged.connect(lambda _yes:self._sync_frn_global_ui())
        self.frn_panel.talkerChanged.connect(lambda _name:self._sync_frn_global_ui())
        self.frn_panel.pttStateChanged.connect(lambda _yes:self._sync_frn_global_ui())
        integration_tabs.addTab(self.frn_panel,"FRN · Alpha")

        # --- Zello Friends & Family Channel API (Alpha) ---------------------
        self.zello_panel = ZelloPanel(self)
        self.zello_panel.connectedChanged.connect(lambda _connected: self.update_start_status())
        self.zello_panel.talkerChanged.connect(lambda _speaker: self.update_start_status())
        self.zello_panel.pttStateChanged.connect(self._sync_zello_ptt_ui)
        self.zello_panel.connectedChanged.connect(self._sync_zello_ptt_ui)
        self.zello_ptt_top_btn.pressed.connect(lambda:self.zello_panel.set_ptt(True))
        self.zello_ptt_top_btn.released.connect(lambda:self.zello_panel.set_ptt(False))
        self._sync_zello_ptt_ui()
        integration_tabs.addTab(self.zello_panel, "Zello · Alpha")

        # --- TeamSpeak -----------------------------------------------------
        ts_page=QWidget(); f=QFormLayout(ts_page)
        self.ts_commander_enabled=QCheckBox("Channel Commander bei Funk-RX automatisch setzen")
        self.ts_commander_enabled.setChecked(True)
        self.ts_commander_enabled.setToolTip(
            "Setzt beim gültigen Funkempfang den Channel Commander und nimmt ihn "
            "nach Ende des Funkdurchgangs wieder zurück."
        )
        self.ts_host=QLineEdit("127.0.0.1")
        self.ts_port=QSpinBox(); self.ts_port.setRange(1,65535); self.ts_port.setValue(25639)
        self.ts_api_key=QLineEdit(); self.ts_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ts_api_key.setPlaceholderText("ClientQuery API-Key")
        self.ts_show_key=QCheckBox("API-Key anzeigen")
        self.ts_show_key.toggled.connect(self.toggle_ts_api_key_visibility)
        load_key=QPushButton("API-Key automatisch laden")
        load_key.setToolTip("Liest den ClientQuery API-Key aus der lokalen TeamSpeak-Konfiguration, wenn möglich.")
        load_key.clicked.connect(self.load_ts_api_key)
        test=QPushButton("TeamSpeak-Verbindung testen")
        test.setToolTip("Prüft ClientQuery, Anmeldung und den aktuellen TeamSpeak-Kontext.")
        test.clicked.connect(self.test_teamspeak)
        self.ts_status=QLabel("TeamSpeak: Modul ausgeschaltet")
        self.ts_status.setWordWrap(True)
        self.ts_status.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.ts_speaker=QLabel("Aktueller TeamSpeak-Sprecher: —")
        self.ts_speaker.setWordWrap(True)
        self.ts_speaker.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.ts_speaker.setStyleSheet("font-size: 20px; font-weight: bold; padding: 8px;")
        self.ts_channel=QLabel("Aktiver TeamSpeak-Channel: —")
        self.ts_channel.setWordWrap(True)
        self.ts_channel.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.ts_channel.setStyleSheet("font-size: 17px; font-weight: bold; padding: 6px;")
        self.ts_channel_combo=QComboBox()
        self.ts_channel_combo.addItem("Channel-Liste noch nicht geladen", None)
        refresh_channels=QPushButton("TeamSpeak-Channels neu laden")
        refresh_channels.setToolTip("Lädt die für den aktuellen TeamSpeak-Server sichtbaren Channels neu.")
        refresh_channels.clicked.connect(self.refresh_ts_channels)
        move_channel=QPushButton("Gateway in ausgewählten Channel verschieben")
        move_channel.setToolTip("Verschiebt nur den eigenen Gateway-Client in den ausgewählten TeamSpeak-Channel.")
        move_channel.clicked.connect(self.move_ts_gateway)
        copy_status=QPushButton("TeamSpeak-Status kopieren")
        copy_status.setToolTip("Kopiert Status, aktiven Channel und Sprecher für eine einfache Fehlersuche.")
        copy_status.clicked.connect(self.copy_teamspeak_status)

        # TeamSpeak-spezifischer Störungsraum gehört zur Integration, nicht zu
        # den allgemeinen Schutz-/Ansageeinstellungen.
        self.protect_room_enabled=QCheckBox("TeamSpeak-Störungsraum-Schutz aktiv")
        self.protect_room_combo=QComboBox()
        self.protect_room_combo.addItem("Channel-Liste noch nicht geladen",None)
        refresh_protect=QPushButton("TeamSpeak-Channels für Störungsraum neu laden")
        refresh_protect.clicked.connect(self.refresh_protection_channels)
        set_room=QPushButton("Ausgewählten Channel als TeamSpeak-Störungsraum setzen")
        set_room.clicked.connect(self.set_selected_disturbance_room)
        clear_room=QPushButton("TeamSpeak-Störungsraum für diesen Server löschen")
        clear_room.clicked.connect(self.clear_disturbance_room)
        self.protect_room_status=QLabel("TeamSpeak-Störungsraum: für diesen Server noch nicht geprüft")
        self.protect_room_status.setWordWrap(True)
        self.protect_room_status.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.protect_move_to_room=QCheckBox("Bei Dauer-RX automatisch in den TeamSpeak-Störungsraum verschieben")
        self.protect_return_channel=QCheckBox("Nach Wiederaktivierung in den vorherigen TeamSpeak-Channel zurückkehren")
        self.protect_return_channel.setChecked(True)
        self.protect_move_to_room.setToolTip("Verschiebt nur den eigenen TeamSpeak-Gateway-Client in den für diesen Server gespeicherten Störungsraum.")
        set_room.setToolTip("Speichert den ausgewählten TeamSpeak-Channel als Störungsraum für den aktuell verbundenen Server.")

        note=QLabel(
            "Das TeamSpeak-Modul ist optional. FunkGateway arbeitet auch bei ausgeschaltetem "
            "oder nicht erreichbarem TeamSpeak normal weiter. Benötigt wird beim klassischen "
            "TS3-Client das aktivierte ClientQuery-Plugin (Standard: 127.0.0.1:25639)."
        )
        note.setWordWrap(True)

        f.addRow(self.ts_commander_enabled)
        f.addRow("ClientQuery Host:",self.ts_host)
        f.addRow("ClientQuery Port:",self.ts_port)
        f.addRow("ClientQuery API-Key:",self.ts_api_key)
        f.addRow("",self.ts_show_key)
        f.addRow(load_key)
        f.addRow(test)
        f.addRow("",self.ts_status)
        f.addRow("",self.ts_channel)
        f.addRow("",self.ts_speaker)
        f.addRow("Ziel-Channel:",self.ts_channel_combo)
        f.addRow(refresh_channels)
        f.addRow(move_channel)
        f.addRow("",copy_status)
        f.addRow(QLabel("<b>TeamSpeak-Störungsraum</b>"))
        ts_tx_note=QLabel(
            "<b>TeamSpeak Audio:</b> Aufnahme/Wiedergabe können auf Standard/Default bleiben; "
            "FunkGateway übernimmt das PipeWire/PulseAudio-Routing. "
            "<b>Hinweis:</b> TS3-ClientQuery kann Mikrofon-Mute und Channel Commander steuern, "
            "aber keinen echten Push-To-Talk-Tastendruck erzeugen. Eine automatische PTT-Betätigung "
            "wird daher nicht vorgetäuscht."
        )
        ts_tx_note.setWordWrap(True)
        f.addRow("",ts_tx_note)

        ts_room_note=QLabel(
            "Hier wird nur festgelegt, welcher TeamSpeak-Channel der Störungsraum ist "
            "und ob FunkGateway ihn bei Dauer-RX automatisch benutzt. WAV-Ansagen und "
            "Wiederholungsintervall liegen neutral unter Schutz → Ansagen und gelten "
            "gemeinsam für TeamSpeak und Mumble."
        )
        ts_room_note.setWordWrap(True)
        f.addRow("",ts_room_note)
        f.addRow("",self.protect_room_enabled)
        f.addRow("Channel auswählen:",self.protect_room_combo)
        f.addRow(refresh_protect)
        f.addRow(set_room)
        f.addRow(clear_room)
        f.addRow("",self.protect_room_status)
        f.addRow("",self.protect_move_to_room)
        f.addRow("",self.protect_return_channel)
        f.addRow("",note)
        integration_tabs.addTab(ts_page,"TeamSpeak")

        # --- Mumble --------------------------------------------------------
        # Task-oriented Mumble panel: everyday status, user/channel admin,
        # technical Ice/SSH settings and protection/bridge are separated.
        mumble_page=QWidget()
        mumble_outer=QVBoxLayout(mumble_page)
        mumble_title=QLabel("<b>Mumble-Integration</b>")
        mumble_note=QLabel(
            "Integrierter Mumble-Client: Verbindung, Audio/PTT, Channels "
            "und Serverliste. Externer Client und Administration liegen "
            "gebündelt unter „Erweitert“."
        )
        mumble_note.setWordWrap(True)
        mumble_outer.addWidget(mumble_title)
        mumble_outer.addWidget(mumble_note)

        # Legacy/external Mumble and Ice/SSH are only shown inside the
        # native client's advanced tab, avoiding another visible tab tier.
        self.mumble_admin_tabs=QTabWidget()

        self.mumble_native_scroll=QScrollArea(self)
        self.mumble_native_scroll.setWidgetResizable(True)
        self.mumble_native_panel=MumbleNativePanel(self.mumble_native_scroll)
        self.mumble_ptt_top_btn.pressed.connect(
            lambda:self.mumble_native_panel.set_mumble_ptt(True)
        )
        self.mumble_ptt_top_btn.released.connect(
            lambda:self.mumble_native_panel.set_mumble_ptt(False)
        )
        self.mumble_native_panel.client.connectedChanged.connect(
            self._sync_mumble_ptt_ui
        )
        self._native_mumble_speakers=[]
        self.mumble_native_panel.client.connectedChanged.connect(
            self._native_mumble_connection_changed
        )
        self.mumble_native_panel.client.speakersChanged.connect(
            self._native_mumble_speakers_changed
        )
        self.mumble_native_panel.client.channelChanged.connect(
            self._native_mumble_channel_changed
        )
        self.mumble_native_scroll.setWidget(self.mumble_native_panel)
        mumble_outer.addWidget(self.mumble_native_scroll,1)

        self.mumble_status=QLabel("Mumble: noch nicht geprüft")
        self.mumble_status.setWordWrap(True); self.mumble_status.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.mumble_channel=QLabel("Aktiver Mumble-Channel: —")
        self.mumble_channel.setWordWrap(True); self.mumble_channel.setStyleSheet("font-size: 17px; font-weight: bold; padding: 6px;")
        self.mumble_speaker=QLabel("Aktueller Mumble-Sprecher: —")
        self.mumble_speaker.setWordWrap(True); self.mumble_speaker.setStyleSheet("font-size: 20px; font-weight: bold; padding: 8px;")
        self.mumble_details=QLabel("Lokale Steuerung: —")
        self.mumble_details.setWordWrap(True); self.mumble_details.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        check_local=QPushButton("Status aktualisieren"); check_local.clicked.connect(self.test_mumble_local)
        install_mumble=QPushButton("Mumble-Komponenten installieren / reparieren")
        install_mumble.clicked.connect(self.install_mumble_components)

        self.mumble_ice_mode=QComboBox()
        self.mumble_ice_mode.addItem("Aus – nur lokale Mumble-Funktionen","off")
        self.mumble_ice_mode.addItem("Direktes Ice (Adminbetrieb)","direct")
        self.mumble_ice_mode.addItem("Ice über SSH-Tunnel (empfohlen für Admin)","ssh")
        self.mumble_ice_mode.addItem("Bridge des Server-Admins (Normalnutzer)","bridge")
        self.mumble_ice_host=QLineEdit("127.0.0.1")
        self.mumble_ice_port=QSpinBox(); self.mumble_ice_port.setRange(1,65535); self.mumble_ice_port.setValue(6502)
        self.mumble_ice_server_id=QSpinBox(); self.mumble_ice_server_id.setRange(1,9999); self.mumble_ice_server_id.setValue(1)
        self.mumble_slice=QLineEdit(); self.mumble_slice.setPlaceholderText("Pfad zur passenden Murmur.ice")
        choose_slice=QPushButton("Murmur.ice auswählen"); choose_slice.clicked.connect(self.choose_mumble_slice)
        slice_row=QHBoxLayout(); slice_row.addWidget(self.mumble_slice); slice_row.addWidget(choose_slice)
        self.mumble_read_secret=QLineEdit(); self.mumble_read_secret.setEchoMode(QLineEdit.EchoMode.Password); self.mumble_read_secret.setPlaceholderText("wird nicht gespeichert")
        self.mumble_write_secret=QLineEdit(); self.mumble_write_secret.setEchoMode(QLineEdit.EchoMode.Password); self.mumble_write_secret.setPlaceholderText("nur für Änderungen; wird nicht gespeichert")
        self.mumble_show_secrets=QCheckBox("Ice-Secrets anzeigen"); self.mumble_show_secrets.toggled.connect(self.toggle_mumble_secrets)
        self.mumble_ssh_host=QLineEdit(); self.mumble_ssh_host.setPlaceholderText("SSH-Server")
        self.mumble_ssh_port=QSpinBox(); self.mumble_ssh_port.setRange(1,65535); self.mumble_ssh_port.setValue(22)
        self.mumble_ssh_user=QLineEdit(); self.mumble_ssh_user.setPlaceholderText("SSH-Benutzer")
        self.mumble_gateway_name=QLineEdit(); self.mumble_gateway_name.setPlaceholderText("automatisch aus lokalem Mumble, sonst hier eintragen")
        self.mumble_gateway_name.textChanged.connect(self._update_mumble_gateway_status)
        self.mumble_bridge_url=QLineEdit(); self.mumble_bridge_url.setPlaceholderText("https://bridge.example.org")
        self.mumble_bridge_token=QLineEdit(); self.mumble_bridge_token.setEchoMode(QLineEdit.EchoMode.Password); self.mumble_bridge_token.setPlaceholderText("persönliches fgw_... Token; wird nicht gespeichert")
        self.mumble_bridge_status=QLabel("Bridge: nicht geprüft")
        self.mumble_bridge_status.setWordWrap(True); self.mumble_bridge_status.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.mumble_ice_status=QLabel("Erweiterte Serversteuerung: nicht eingerichtet")
        self.mumble_ice_status.setWordWrap(True); self.mumble_ice_status.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)

        self.mumble_channel_combo=QComboBox(); self.mumble_channel_combo.addItem("Ice-Channel-Liste noch nicht geladen",None)
        self.mumble_channel_combo.setVisible(False)
        self.mumble_channel_list=QListWidget(); self.mumble_channel_list.setMinimumHeight(220)
        self.mumble_channel_list.itemSelectionChanged.connect(self._mumble_channel_list_selected)
        self.mumble_user_list=QListWidget(); self.mumble_user_list.setMinimumHeight(220)
        self.mumble_user_status=QLabel("Benutzerliste: noch nicht geladen"); self.mumble_user_status.setWordWrap(True)
        self.mumble_room_count=QLabel("Raumliste: noch nicht geladen")

        self.mumble_disturbance_combo=QComboBox(); self.mumble_disturbance_combo.addItem("Störungsraum noch nicht gewählt",None)
        self.mumble_disturbance_status=QLabel("Mumble-Störungsraum: nicht eingerichtet"); self.mumble_disturbance_status.setWordWrap(True)
        self.protect_move_to_mumble_room=QCheckBox("Bei Dauer-RX automatisch in den Mumble-Störungsraum verschieben")
        self.protect_return_mumble_channel=QCheckBox("Nach Wiederaktivierung in den vorherigen Mumble-Channel zurückkehren")
        self.protect_return_mumble_channel.setChecked(True)

        status_page=QWidget(); sf=QFormLayout(status_page)
        status_hint=QLabel("Schneller Überblick über den lokal laufenden Mumble-Client."); status_hint.setWordWrap(True)
        sf.addRow(status_hint); sf.addRow(check_local); sf.addRow(install_mumble)
        sf.addRow("",self.mumble_status); sf.addRow("",self.mumble_channel); sf.addRow("",self.mumble_speaker); sf.addRow("",self.mumble_details)
        self.mumble_admin_tabs.addTab(status_page,"Status")

        admin_page=QWidget(); av=QVBoxLayout(admin_page)
        admin_hint=QLabel("Benutzer links auswählen, Zielraum rechts auswählen und anschließend verschieben. „Benutzer & Räume aktualisieren“ lädt beide Listen gemeinsam.")
        admin_hint.setWordWrap(True); av.addWidget(admin_hint)
        cols=QHBoxLayout()
        user_box=QGroupBox("Verbundene Benutzer"); uv=QVBoxLayout(user_box)
        uv.addWidget(self.mumble_user_list,1)
        self.mumble_gateway_status=QLabel("Gateway-Benutzer: automatisch / noch nicht gesetzt")
        self.mumble_gateway_status.setWordWrap(True)
        set_gateway_user=QPushButton("Markierten Benutzer als Gateway setzen")
        set_gateway_user.clicked.connect(self.set_selected_mumble_gateway)
        uv.addWidget(self.mumble_user_status)
        uv.addWidget(self.mumble_gateway_status)
        uv.addWidget(set_gateway_user)
        room_box=QGroupBox("Mumble-Räume"); rv=QVBoxLayout(room_box); rv.addWidget(self.mumble_channel_list,1); rv.addWidget(self.mumble_room_count)
        cols.addWidget(user_box,1); cols.addWidget(room_box,1); av.addLayout(cols,1)
        admin_buttons=QHBoxLayout()
        refresh_admin=QPushButton("Benutzer & Räume aktualisieren"); refresh_admin.clicked.connect(self.refresh_mumble_admin)
        move_selected_user=QPushButton("Benutzer → Raum verschieben"); move_selected_user.clicked.connect(self.move_selected_mumble_user_manual)
        move_mumble=QPushButton("Gateway → Raum verschieben"); move_mumble.clicked.connect(self.move_mumble_gateway_manual)
        admin_buttons.addWidget(refresh_admin); admin_buttons.addWidget(move_selected_user); admin_buttons.addWidget(move_mumble); av.addLayout(admin_buttons)
        self.mumble_admin_tabs.addTab(admin_page,"Benutzer & Räume")

        ice_page=QWidget(); ice_scroll=QScrollArea(); ice_scroll.setWidgetResizable(True)
        ice_content=QWidget(); icef=QFormLayout(ice_content); ice_scroll.setWidget(ice_content)
        ice_page_layout=QVBoxLayout(ice_page); ice_page_layout.addWidget(ice_scroll)
        ice_hint=QLabel("Direktes Ice/SSH ist für Server-Admins bzw. eigene Server gedacht. Read- und Write-Secret werden nicht gespeichert."); ice_hint.setWordWrap(True)
        icef.addRow(ice_hint); icef.addRow("Anbindung:",self.mumble_ice_mode)
        icef.addRow("Ice Host:",self.mumble_ice_host); icef.addRow("Ice Port:",self.mumble_ice_port); icef.addRow("Server-ID:",self.mumble_ice_server_id)
        icef.addRow("Murmur.ice:",slice_row); icef.addRow("Ice Read-Secret:",self.mumble_read_secret); icef.addRow("Ice Write-Secret:",self.mumble_write_secret); icef.addRow("",self.mumble_show_secrets)
        icef.addRow("SSH-Server:",self.mumble_ssh_host); icef.addRow("SSH-Port:",self.mumble_ssh_port); icef.addRow("SSH-Benutzer:",self.mumble_ssh_user)
        icef.addRow("Gateway-Mumble-Name:",self.mumble_gateway_name)
        start_tunnel=QPushButton("SSH-Tunnel starten / prüfen"); start_tunnel.clicked.connect(self.start_mumble_ssh_tunnel)
        stop_tunnel=QPushButton("SSH-Tunnel stoppen"); stop_tunnel.clicked.connect(self.stop_mumble_ssh_tunnel)
        tunnel_buttons=QHBoxLayout(); tunnel_buttons.addWidget(start_tunnel); tunnel_buttons.addWidget(stop_tunnel)
        detect_ice=QPushButton("Ice-Einstellungen automatisch erkennen"); detect_ice.clicked.connect(self.detect_mumble_ice_settings)
        test_ice=QPushButton("Ice-Verbindung testen"); test_ice.clicked.connect(self.test_mumble_ice)
        ssh_help=QPushButton("SSH sicher einrichten – Anleitung"); ssh_help.clicked.connect(self.show_mumble_ssh_help)
        icef.addRow(tunnel_buttons); icef.addRow(detect_ice); icef.addRow(test_ice); icef.addRow(ssh_help); icef.addRow("",self.mumble_ice_status)
        self.mumble_admin_tabs.addTab(ice_page,"Ice / SSH")

        protect_page=QWidget(); pf=QFormLayout(protect_page)
        room_note=QLabel("Störungsraum und automatische Rückkehr betreffen den Gateway-Benutzer. Die gemeinsamen Ansagen werden weiterhin unter Schutz konfiguriert."); room_note.setWordWrap(True)
        set_mumble_room=QPushButton("Ausgewählten Channel als Mumble-Störungsraum setzen"); set_mumble_room.clicked.connect(self.set_mumble_disturbance_room)
        pf.addRow(QLabel("<b>Störungsraum / Schutz</b>")); pf.addRow(room_note); pf.addRow("Störungsraum:",self.mumble_disturbance_combo); pf.addRow(set_mumble_room)
        pf.addRow("",self.mumble_disturbance_status); pf.addRow("",self.protect_move_to_mumble_room); pf.addRow("",self.protect_return_mumble_channel)
        bridge_help=QLabel("Im Bridge-Modus erhält der normale Gatewaybetreiber nur Bridge-Adresse und persönliches Token. Globale Ice-Secrets bleiben beim Server-Admin."); bridge_help.setWordWrap(True)
        test_bridge=QPushButton("Bridge-Verbindung / Token prüfen"); test_bridge.clicked.connect(self.test_mumble_bridge)
        export_admin=QPushButton("Admin-Paket speichern / weitergeben"); export_admin.clicked.connect(self.save_mumble_admin_package)
        pf.addRow(QLabel("<b>Bridge</b>")); pf.addRow(bridge_help); pf.addRow("Bridge-Adresse:",self.mumble_bridge_url); pf.addRow("Persönliches Token:",self.mumble_bridge_token)
        pf.addRow(test_bridge); pf.addRow(export_admin); pf.addRow("",self.mumble_bridge_status)
        self.mumble_admin_tabs.addTab(protect_page,"Schutz & Bridge")
        self.mumble_native_panel.mumble_tabs.addTab(
            self.mumble_admin_tabs,"Erweitert"
        )
        self._apply_mumble_view_level()

        integration_tabs.addTab(mumble_page,"Mumble")

        self.tabs.addTab(w,"Integrationen")

    def build_dtmf(self):
        page=QWidget()
        f=QFormLayout(page)

        self.dtmf_enabled=QCheckBox("DTMF-Steuerung aktiv")
        self.dtmf_suppress_voip=QCheckBox("DTMF-Töne nicht an VoIP übertragen")
        self.dtmf_suppress_voip.setChecked(True)
        self.dtmf_start_char=QLineEdit("*"); self.dtmf_start_char.setMaxLength(1)
        self.dtmf_end_char=QLineEdit("#"); self.dtmf_end_char.setMaxLength(1)
        self.dtmf_interdigit_ms=QSpinBox(); self.dtmf_interdigit_ms.setRange(500,10000); self.dtmf_interdigit_ms.setValue(2000); self.dtmf_interdigit_ms.setSuffix(" ms")
        self.dtmf_session_max_s=QSpinBox(); self.dtmf_session_max_s.setRange(2,60); self.dtmf_session_max_s.setValue(10); self.dtmf_session_max_s.setSuffix(" s")
        self.dtmf_release_ms=QSpinBox(); self.dtmf_release_ms.setRange(0,2000); self.dtmf_release_ms.setValue(250); self.dtmf_release_ms.setSuffix(" ms")
        self.dtmf_status=QLabel("DTMF: bereit")
        self.dtmf_status.setWordWrap(True)

        self.dtmf_enabled.toggled.connect(self._apply_dtmf_detector_settings)
        self.dtmf_suppress_voip.toggled.connect(self._apply_dtmf_detector_settings)

        f.addRow("",self.dtmf_enabled)
        f.addRow("",self.dtmf_suppress_voip)
        f.addRow("Startzeichen:",self.dtmf_start_char)
        f.addRow("Abschlusszeichen:",self.dtmf_end_char)
        f.addRow("Timeout zwischen Zeichen:",self.dtmf_interdigit_ms)
        f.addRow("Maximale DTMF-Session:",self.dtmf_session_max_s)
        f.addRow("VoIP-Freigabe nach Code:",self.dtmf_release_ms)
        f.addRow("",self.dtmf_status)

        note=QLabel(
            "Standard: * startet eine Steuersitzung und # beendet sie. "
            "Sobald die Sitzung begonnen hat, wird Funk→VoIP stummgeschaltet. "
            "Die einzelnen DTMF-Töne werden mit kurzem Audio-Lookahead ebenfalls unterdrückt, "
            "damit TeamSpeak/Mumble nicht mit Steuertönen zugespammt werden."
        )
        note.setWordWrap(True)
        f.addRow("",note)

        f.addRow(QLabel("<b>DTMF-AUTH (optional)</b>"))
        self.dtmf_auth_enabled=QCheckBox("DTMF-Befehle können per AUTH geschützt werden")
        self.dtmf_auth_method=QComboBox()
        self.dtmf_auth_method.addItem("PIN","pin")
        self.dtmf_auth_method.addItem("TOTP (Authenticator-App)","totp")
        self.dtmf_auth_prefix=QLineEdit("*00*")
        self.dtmf_auth_logout_code=QLineEdit("*00*0#")
        self.dtmf_auth_valid_s=QSpinBox(); self.dtmf_auth_valid_s.setRange(10,3600); self.dtmf_auth_valid_s.setValue(180); self.dtmf_auth_valid_s.setSuffix(" s")
        self.dtmf_auth_max_attempts=QSpinBox(); self.dtmf_auth_max_attempts.setRange(1,10); self.dtmf_auth_max_attempts.setValue(3)
        self.dtmf_auth_lockout_s=QSpinBox(); self.dtmf_auth_lockout_s.setRange(10,3600); self.dtmf_auth_lockout_s.setValue(60); self.dtmf_auth_lockout_s.setSuffix(" s")
        self.dtmf_auth_pin_edit=QLineEdit()
        self.dtmf_auth_pin_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.dtmf_auth_pin_edit.setPlaceholderText("neuen PIN eingeben – 3 bis 12 Ziffern")
        self.dtmf_auth_status=QLabel("AUTH: nicht aktiv")
        self.dtmf_auth_status.setWordWrap(True)
        pin_btn=QPushButton("PIN übernehmen")
        pin_btn.clicked.connect(self._set_dtmf_auth_pin_from_ui)
        pinrow=QHBoxLayout(); pinrow.addWidget(self.dtmf_auth_pin_edit,1); pinrow.addWidget(pin_btn)
        f.addRow("",self.dtmf_auth_enabled)
        f.addRow("AUTH-Verfahren:",self.dtmf_auth_method)
        f.addRow("AUTH-Präfix:",self.dtmf_auth_prefix)
        f.addRow("AUTH beenden:",self.dtmf_auth_logout_code)
        f.addRow("AUTH-Gültigkeit:",self.dtmf_auth_valid_s)
        f.addRow("Fehlversuche max.:",self.dtmf_auth_max_attempts)
        f.addRow("Sperrzeit:",self.dtmf_auth_lockout_s)
        f.addRow("PIN:",pinrow)

        self.dtmf_totp_digits=QSpinBox(); self.dtmf_totp_digits.setRange(6,8); self.dtmf_totp_digits.setValue(6)
        self.dtmf_totp_period=QSpinBox(); self.dtmf_totp_period.setRange(15,120); self.dtmf_totp_period.setValue(30); self.dtmf_totp_period.setSuffix(" s")
        self.dtmf_totp_window=QSpinBox(); self.dtmf_totp_window.setRange(0,2); self.dtmf_totp_window.setValue(1)
        self.dtmf_totp_label=QLineEdit("FunkGateway")
        self.dtmf_totp_account=QLineEdit("DTMF")
        self.dtmf_totp_secret_view=QLineEdit(); self.dtmf_totp_secret_view.setReadOnly(True)
        self.dtmf_totp_uri_view=QLineEdit(); self.dtmf_totp_uri_view.setReadOnly(True)
        gen_totp_btn=QPushButton("TOTP-Geheimnis erzeugen")
        gen_totp_btn.clicked.connect(self._generate_dtmf_totp_secret)
        copy_uri_btn=QPushButton("otpauth-URI kopieren")
        copy_uri_btn.clicked.connect(self._copy_dtmf_totp_uri)
        qr_btn=QPushButton("QR-Code anzeigen")
        qr_btn.clicked.connect(self._show_dtmf_totp_qr)
        totp_btns=QHBoxLayout()
        totp_btns.addWidget(gen_totp_btn)
        totp_btns.addWidget(copy_uri_btn)
        totp_btns.addWidget(qr_btn)
        f.addRow("TOTP-Ziffern:",self.dtmf_totp_digits)
        f.addRow("TOTP-Zeitraum:",self.dtmf_totp_period)
        f.addRow("TOTP-Toleranz ± Schritte:",self.dtmf_totp_window)
        f.addRow("TOTP-Anzeigename:",self.dtmf_totp_label)
        f.addRow("TOTP-Konto:",self.dtmf_totp_account)
        f.addRow("TOTP-Geheimnis:",self.dtmf_totp_secret_view)
        f.addRow("Authenticator-URI:",self.dtmf_totp_uri_view)
        f.addRow("",totp_btns)

        f.addRow("",self.dtmf_auth_status)

        auth_note=QLabel(
            "PIN: Beispiel Präfix *00*, PIN 4711 → *00*4711#. "
            "TOTP: denselben Präfix mit dem aktuellen Authenticator-Code senden. "
            "TOTP funktioniert offline, benötigt aber eine korrekte Systemzeit. "
            "Bereits erfolgreich verwendete TOTP-Zeitschritte werden gegen Wiederholung gesperrt."
        )
        auth_note.setWordWrap(True)
        f.addRow("",auth_note)

        self.dtmf_auth_success_wav=QLineEdit()
        self.dtmf_auth_required_wav=QLineEdit()
        self.dtmf_auth_failed_wav=QLineEdit()
        f.addRow("",self._default_wav_hint_label())
        for label_text,field in (
            ("Ansage „AUTH erfolgreich“:",self.dtmf_auth_success_wav),
            ("Ansage „AUTH erforderlich“:",self.dtmf_auth_required_wav),
            ("Ansage „AUTH fehlgeschlagen“:",self.dtmf_auth_failed_wav),
        ):
            b=QPushButton("…")
            b.clicked.connect(lambda _checked=False, fld=field:self.choose_protection_wav(fld))
            rr=QHBoxLayout(); rr.addWidget(field,1); rr.addWidget(b)
            f.addRow(label_text,rr)

        f.addRow(QLabel("<b>AUTH-Pflicht pro Funktion</b>"))
        self.dtmf_auth_req_parrot=QCheckBox("Papagei EIN")
        self.dtmf_auth_req_voip=QCheckBox("Normaler VoIP-/Gateway-Betrieb")
        self.dtmf_auth_req_ts_mute=QCheckBox("TeamSpeak MUTE")
        self.dtmf_auth_req_ts_unmute=QCheckBox("TeamSpeak UNMUTE")
        self.dtmf_auth_req_ts_deaf=QCheckBox("TeamSpeak DEAF")
        self.dtmf_auth_req_ts_undeaf=QCheckBox("TeamSpeak UNDEAF")
        self.dtmf_auth_req_mumble_mute=QCheckBox("Mumble MUTE")
        self.dtmf_auth_req_mumble_unmute=QCheckBox("Mumble UNMUTE")
        self.dtmf_auth_req_mumble_deaf=QCheckBox("Mumble DEAF")
        self.dtmf_auth_req_mumble_undeaf=QCheckBox("Mumble UNDEAF")
        for cb in (
            self.dtmf_auth_req_parrot,self.dtmf_auth_req_voip,
            self.dtmf_auth_req_ts_mute,self.dtmf_auth_req_ts_unmute,
            self.dtmf_auth_req_ts_deaf,self.dtmf_auth_req_ts_undeaf,
            self.dtmf_auth_req_mumble_mute,self.dtmf_auth_req_mumble_unmute,
            self.dtmf_auth_req_mumble_deaf,self.dtmf_auth_req_mumble_undeaf,
        ):
            cb.setChecked(True)
            f.addRow("",cb)

        f.addRow(QLabel("<b>Betriebsart</b>"))
        self.dtmf_code_parrot_on=QLineEdit("*91#")
        self.dtmf_code_voip_on=QLineEdit("*90#")
        f.addRow("Papagei EIN:",self.dtmf_code_parrot_on)
        f.addRow("Normaler VoIP-Betrieb:",self.dtmf_code_voip_on)

        f.addRow(QLabel("<b>TeamSpeak – lokaler Gateway-Client</b>"))
        self.dtmf_code_ts_mute=QLineEdit("*51#")
        self.dtmf_code_ts_unmute=QLineEdit("*52#")
        self.dtmf_code_ts_deaf=QLineEdit("*53#")
        self.dtmf_code_ts_undeaf=QLineEdit("*54#")
        f.addRow("TS Mikrofon MUTE:",self.dtmf_code_ts_mute)
        f.addRow("TS Mikrofon UNMUTE:",self.dtmf_code_ts_unmute)
        f.addRow("TS DEAF / Ausgabe stumm:",self.dtmf_code_ts_deaf)
        f.addRow("TS UNDEAF:",self.dtmf_code_ts_undeaf)

        f.addRow(QLabel("<b>Mumble – lokaler Gateway-Client</b>"))
        self.dtmf_code_mumble_mute=QLineEdit("*61#")
        self.dtmf_code_mumble_unmute=QLineEdit("*62#")
        self.dtmf_code_mumble_deaf=QLineEdit("*63#")
        self.dtmf_code_mumble_undeaf=QLineEdit("*64#")
        f.addRow("Mumble MUTE:",self.dtmf_code_mumble_mute)
        f.addRow("Mumble UNMUTE:",self.dtmf_code_mumble_unmute)
        f.addRow("Mumble DEAF:",self.dtmf_code_mumble_deaf)
        f.addRow("Mumble UNDEAF:",self.dtmf_code_mumble_undeaf)

        f.addRow(QLabel("<b>Vollzugsmeldung über Funk</b>"))
        f.addRow("",self._default_wav_hint_label())
        self.dtmf_ack_enabled=QCheckBox("Nach ausgeführtem DTMF-Befehl Bestätigung über Funk senden")
        self.dtmf_ack_enabled.setChecked(True)
        self.dtmf_ack_tail_ms=QSpinBox()
        self.dtmf_ack_tail_ms.setRange(0,5000)
        self.dtmf_ack_tail_ms.setValue(2500)
        self.dtmf_ack_tail_ms.setSuffix(" ms")
        self.dtmf_ack_tail_ms.setToolTip(
            "PTT-Nachlauf nach dem Ende der Vollzugsmeldungs-WAV. "
            "Bei virtuellen PulseAudio/PipeWire-Sinks kann noch Audio gepuffert sein. "
            "Standard: 2500 ms."
        )
        self.dtmf_ack_parrot_wav=QLineEdit()
        self.dtmf_ack_voip_wav=QLineEdit()
        self.dtmf_ack_default_wav=QLineEdit()
        ack_parrot_btn=QPushButton("…")
        ack_voip_btn=QPushButton("…")
        ack_default_btn=QPushButton("…")
        ack_parrot_btn.clicked.connect(lambda:self.choose_protection_wav(self.dtmf_ack_parrot_wav))
        ack_voip_btn.clicked.connect(lambda:self.choose_protection_wav(self.dtmf_ack_voip_wav))
        ack_default_btn.clicked.connect(lambda:self.choose_protection_wav(self.dtmf_ack_default_wav))
        f.addRow("PTT-Nachlauf Vollzugsmeldung:",self.dtmf_ack_tail_ms)
        rr=QHBoxLayout(); rr.addWidget(self.dtmf_ack_parrot_wav,1); rr.addWidget(ack_parrot_btn)
        f.addRow("Ansage „Papagei aktiv“:",rr)
        rr=QHBoxLayout(); rr.addWidget(self.dtmf_ack_voip_wav,1); rr.addWidget(ack_voip_btn)
        f.addRow("Ansage „Gateway aktiv“:",rr)
        rr=QHBoxLayout(); rr.addWidget(self.dtmf_ack_default_wav,1); rr.addWidget(ack_default_btn)
        f.addRow("Optionale Standard-Bestätigung:",rr)

        ack_note=QLabel(
            "Für Papagei EIN und normalen VoIP-/Gateway-Betrieb ist eine Funk-Bestätigung "
            "besonders sinnvoll. Die Ansage wird erst nach erfolgreicher Ausführung des "
            "DTMF-Befehls gesendet. Ist keine WAV hinterlegt, wird nur geloggt. "
            "Der PTT-Nachlauf hält den Sender nach dem WAV-Ende noch kurz offen, damit "
            "gepuffertes Audio im virtuellen Audiosystem vollständig über Funk herausläuft."
        )
        ack_note.setWordWrap(True)
        f.addRow("",ack_note)

        f.addRow(QLabel("<b>Raumwechsel per DTMF</b>"))
        rooms_note=QLabel(
            "TeamSpeak-Räume werden über ClientQuery geladen. "
            "Mumble-Räume werden bei direktem Ice/SSH aus der Serverliste geladen. "
            "Der eingeschränkte Mumble-Bridge-Modus erlaubt absichtlich keine beliebigen Raumwechsel."
        )
        rooms_note.setWordWrap(True)
        f.addRow("",rooms_note)

        load_rooms=QPushButton("TeamSpeak-/Mumble-Raumlisten für DTMF laden")
        load_rooms.clicked.connect(self.refresh_dtmf_room_lists)
        f.addRow(load_rooms)

        self.dtmf_ts_room_rows=[]
        self.dtmf_mumble_room_rows=[]
        self.dtmf_ts_room_auth=[]
        self.dtmf_mumble_room_auth=[]
        for i in range(1,6):
            code=QLineEdit()
            code.setPlaceholderText(f"z. B. *1{i}#")
            combo=QComboBox(); combo.addItem("TeamSpeak-Raumliste laden",None)
            auth_cb=QCheckBox("AUTH"); auth_cb.setChecked(True)
            row=QHBoxLayout(); row.addWidget(code); row.addWidget(combo,1); row.addWidget(auth_cb)
            f.addRow(f"TS Raum {i} – Code / Ziel:",row)
            self.dtmf_ts_room_rows.append((code,combo))
            self.dtmf_ts_room_auth.append(auth_cb)

        for i in range(1,6):
            code=QLineEdit()
            code.setPlaceholderText(f"z. B. *2{i}#")
            combo=QComboBox(); combo.addItem("Mumble-Raumliste laden",None)
            auth_cb=QCheckBox("AUTH"); auth_cb.setChecked(True)
            row=QHBoxLayout(); row.addWidget(code); row.addWidget(combo,1); row.addWidget(auth_cb)
            f.addRow(f"Mumble Raum {i} – Code / Ziel:",row)
            self.dtmf_mumble_room_rows.append((code,combo))
            self.dtmf_mumble_room_auth.append(auth_cb)

        self.dtmf_test_code=QLineEdit()
        self.dtmf_test_code.setPlaceholderText("*91#")
        test_btn=QPushButton("DTMF-Code intern testen")
        test_btn.clicked.connect(lambda:self._execute_dtmf_code(self._clean_dtmf_code(self.dtmf_test_code.text()),test_only=True))
        tr=QHBoxLayout(); tr.addWidget(self.dtmf_test_code); tr.addWidget(test_btn)
        f.addRow("Test ohne Funk:",tr)

        pdf_btn=QPushButton("DTMF-Code-Liste als PDF speichern …")
        pdf_btn.setToolTip(
            "Erstellt eine druckfertige A4-PDF mit allen aktuell eingestellten "
            "DTMF-Codes einschließlich TeamSpeak-/Mumble-Raumwechseln."
        )
        pdf_btn.clicked.connect(self.export_dtmf_codes_pdf)
        f.addRow("",pdf_btn)

        self.tabs.addTab(page,"DTMF")

    def build_protection(self):
        w=QWidget()
        outer=QVBoxLayout(w)
        protection_tabs=QTabWidget()
        outer.addWidget(protection_tabs)

        # --- Allgemein -----------------------------------------------------
        general=QWidget(); f=QFormLayout(general)
        self.protect_rx_enabled=QCheckBox("Dauer-RX-Schutz aktiv")
        self.protect_rx_seconds=QSpinBox(); self.protect_rx_seconds.setRange(10,3600); self.protect_rx_seconds.setValue(180); self.protect_rx_seconds.setSuffix(" s")
        self.protect_auto_unmute=QCheckBox("Nach einer Zeit automatisch wieder aktivieren")
        self.protect_unmute_seconds=QSpinBox(); self.protect_unmute_seconds.setRange(5,3600); self.protect_unmute_seconds.setValue(60); self.protect_unmute_seconds.setSuffix(" s")
        self.protect_require_rx_free=QCheckBox("Nur wieder aktivieren, wenn Funk-RX stabil frei war")
        self.protect_require_rx_free.setChecked(True)
        self.protect_free_seconds=QSpinBox(); self.protect_free_seconds.setRange(1,60); self.protect_free_seconds.setValue(3); self.protect_free_seconds.setSuffix(" s")
        self.protect_free_threshold=QSpinBox(); self.protect_free_threshold.setRange(-80,-5); self.protect_free_threshold.setValue(-30); self.protect_free_threshold.setSuffix(" dBFS")
        reactivate=QPushButton("Gateway jetzt wieder aktivieren")
        reactivate.clicked.connect(lambda:self.unmute_gateway("manuell"))

        self.protect_rx_enabled.setToolTip("Schaltet das Gateway stumm, wenn Funk-RX länger als die eingestellte Zeit dauerhaft aktiv bleibt.")
        self.protect_rx_seconds.setToolTip("Nach dieser Dauer eines ununterbrochenen Funkempfangs wird der Schutz ausgelöst.")
        self.protect_auto_unmute.setToolTip("FunkGateway kann sich nach einer Schutzabschaltung selbst wieder aktivieren.")
        self.protect_require_rx_free.setToolTip("Automatische Wiederaktivierung erst, wenn Funk-RX für die eingestellte Zeit durchgehend frei und leise genug war.")
        self.protect_free_seconds.setToolTip("So lange muss Funk-RX ohne Unterbrechung frei bleiben. Ein kurzer Frei-Impuls reicht nicht.")
        self.protect_free_threshold.setToolTip("Für die Schutzfreigabe muss der RX-Pegel während der ganzen Frei-Zeit unter diesem Wert bleiben.")
        reactivate.setToolTip("Hebt eine Schutzabschaltung auf und gibt das Gateway wieder frei.")

        f.addRow("Dauer-RX:",self.protect_rx_enabled)
        f.addRow("Dauer-RX erkannt nach:",self.protect_rx_seconds)
        f.addRow("Wiederanlauf:",self.protect_auto_unmute)
        f.addRow("Wieder aktivieren nach:",self.protect_unmute_seconds)
        f.addRow("",self.protect_require_rx_free)
        f.addRow("Stabil frei für:",self.protect_free_seconds)
        f.addRow("Schutz-Frei-Schwelle:",self.protect_free_threshold)
        f.addRow(reactivate)
        general_note=QLabel(
            "Die Auswahl der jeweiligen Störungsräume liegt bei der passenden Integration: "
            "Integrationen → TeamSpeak bzw. Integrationen → Mumble."
        )
        general_note.setWordWrap(True)
        f.addRow("",general_note)
        protection_tabs.addTab(general,"Allgemein")

        # --- Gemeinsame Ansagen -------------------------------------------
        announcements=QWidget(); af=QFormLayout(announcements)
        self.protect_room_repeat=QCheckBox("Störungsraum-Ansage regelmäßig wiederholen")
        self.protect_room_repeat.setChecked(True)
        self.protect_room_repeat_min=QSpinBox(); self.protect_room_repeat_min.setRange(1,1440); self.protect_room_repeat_min.setValue(10); self.protect_room_repeat_min.setSuffix(" min")

        self.protect_mute_wav=QLineEdit()
        b1=QPushButton("WAV auswählen"); b1.clicked.connect(lambda:self.choose_protection_wav(self.protect_mute_wav))
        r1=QHBoxLayout(); r1.addWidget(self.protect_mute_wav); r1.addWidget(b1)

        self.protect_room_wav=QLineEdit()
        b2=QPushButton("WAV auswählen"); b2.clicked.connect(lambda:self.choose_protection_wav(self.protect_room_wav))
        r2=QHBoxLayout(); r2.addWidget(self.protect_room_wav); r2.addWidget(b2)

        self.protect_restore_wav=QLineEdit()
        b3=QPushButton("WAV auswählen"); b3.clicked.connect(lambda:self.choose_protection_wav(self.protect_restore_wav))
        r3=QHBoxLayout(); r3.addWidget(self.protect_restore_wav); r3.addWidget(b3)

        shared_note=QLabel(
            "<b>Diese Ansagen sind integrationsneutral.</b> Sie werden für TeamSpeak und "
            "Mumble gleichermaßen benutzt. Spätere Integrationen können denselben "
            "Schutz-Audiopfad ebenfalls verwenden."
        )
        shared_note.setWordWrap(True)
        self.protect_room_repeat.setToolTip("Wiederholt die gemeinsame Störungsraum-Ansage nach dem eingestellten Zeitraum – unabhängig davon, ob TeamSpeak oder Mumble verwendet wird.")

        af.addRow("",shared_note)
        af.addRow("",self._default_wav_hint_label())
        af.addRow("Ansage bei Stummschaltung:",r1)
        af.addRow("Ansage im Störungsraum:",r2)
        af.addRow("",self.protect_room_repeat)
        af.addRow("Wiederholintervall:",self.protect_room_repeat_min)
        af.addRow("Ansage bei Wiederaktivierung:",r3)
        protection_tabs.addTab(announcements,"Ansagen")

        # --- Selbstrücklauf ------------------------------------------------
        return_page=QWidget(); rf=QFormLayout(return_page)
        self.return_guard_enabled=QCheckBox("Selbstrücklauf-Schutz aktiv")
        self.return_guard_enabled.setChecked(True)

        self.return_after_voip=QCheckBox("Nach VoIP-Durchgang (TeamSpeak / Mumble / andere Internetquellen)")
        self.return_after_voip.setChecked(True)
        self.return_after_beacon=QCheckBox("Nach Rufzeichenbake")
        self.return_after_beacon.setChecked(True)
        self.return_after_roger=QCheckBox("Nach Rogerbeep / CW-K")
        self.return_after_roger.setChecked(True)
        self.return_after_protection=QCheckBox("Nach Schutzansagen / WAV-Ausgaben")
        self.return_after_protection.setChecked(True)
        self.return_after_manual=QCheckBox("Nach manuellen lokalen Aussendungen")
        self.return_after_manual.setChecked(False)

        self.return_guard_ms=QSpinBox(); self.return_guard_ms.setRange(0,15000); self.return_guard_ms.setValue(3500); self.return_guard_ms.setSuffix(" ms")
        self.return_max_tail_ms=QSpinBox(); self.return_max_tail_ms.setRange(100,15000); self.return_max_tail_ms.setValue(2500); self.return_max_tail_ms.setSuffix(" ms")
        self.return_real_passage_ms=QSpinBox(); self.return_real_passage_ms.setRange(500,60000); self.return_real_passage_ms.setValue(5000); self.return_real_passage_ms.setSuffix(" ms")
        self.return_repeat_wait_ms=QSpinBox(); self.return_repeat_wait_ms.setRange(0,30000); self.return_repeat_wait_ms.setValue(3000); self.return_repeat_wait_ms.setSuffix(" ms")
        self.return_window_s=QSpinBox(); self.return_window_s.setRange(5,300); self.return_window_s.setValue(30); self.return_window_s.setSuffix(" s")
        self.return_count_limit=QSpinBox(); self.return_count_limit.setRange(1,20); self.return_count_limit.setValue(3)

        self.return_escalate=QCheckBox("Bei wiederholtem Selbstrücklauf Gateway-Schutz aktivieren")
        self.return_escalate.setChecked(True)
        self.return_move_rooms=QCheckBox("Bei Schutzaktivierung konfigurierte TeamSpeak-/Mumble-Störungsräume verwenden")
        self.return_move_rooms.setChecked(True)

        self.return_lost_wav=QLineEdit()
        rb=QPushButton("WAV auswählen")
        rb.clicked.connect(lambda:self.choose_protection_wav(self.return_lost_wav))
        rr=QHBoxLayout(); rr.addWidget(self.return_lost_wav); rr.addWidget(rb)
        rf_default_wav_note=self._default_wav_hint_label()

        defaults = {
            self.return_guard_ms:"Schutzfenster nach Sendeende. RX, das in diesem Fenster beginnt, wird zunächst nicht zu VoIP übertragen. Standard: 3500 ms.",
            self.return_max_tail_ms:"Bis zu dieser RX-Dauer wird ein blockierter Impuls als kurzer Rücklauf gezählt. Standard: 2500 ms.",
            self.return_real_passage_ms:"Ab dieser Dauer gilt ein blockierter RX als wahrscheinlich echter Funkdurchgang. Danach kann eine Wiederholungsansage gesendet werden. Standard: 5000 ms.",
            self.return_repeat_wait_ms:"Wartezeit nach Ende des verlorenen Durchgangs bis zur Hinweisansage. Standard: 3000 ms.",
            self.return_window_s:"Zeitraum, in dem Rücklaufereignisse für die Eskalation gezählt werden. Standard: 30 Sekunden.",
            self.return_count_limit:"Anzahl kurzer Rückläufe im Beobachtungszeitraum bis zur Schutzaktivierung. Standard: 3 Ereignisse.",
        }
        for widget,tip in defaults.items():
            widget.setToolTip(tip)

        intro=QLabel(
            "Der Selbstrücklauf-Schutz startet nach den unten ausgewählten eigenen HF-Aussendungen. "
            "Beginnt RX innerhalb des Schutzfensters, wird der komplette RX-Durchgang vermessen und "
            "bis zu seinem Ende nicht an TeamSpeak/Mumble weitergegeben. Beginnt ein Funker erst nach "
            "dem Schutzfenster, läuft sein Durchgang normal; lange normale RX-Durchgänge bleiben Aufgabe "
            "des bestehenden Dauer-RX-Schutzes."
        ); intro.setWordWrap(True)

        lost_note=QLabel(
            "Ist ein innerhalb des Schutzfensters begonnener RX länger als die Schwelle „echter Durchgang“, "
            "wird er nicht als kurzer Rücklauf gezählt. Optional wird nach seinem Ende die gewählte WAV über HF "
            "gesendet, damit der Funker seinen nicht übertragenen Durchgang nach der eingestellten Wartezeit wiederholen kann."
        ); lost_note.setWordWrap(True)

        rf.addRow("",intro)
        rf.addRow("",self.return_guard_enabled)
        rf.addRow(QLabel("<b>Schutz starten nach:</b>"))
        rf.addRow("",self.return_after_voip)
        rf.addRow("",self.return_after_beacon)
        rf.addRow("",self.return_after_roger)
        rf.addRow("",self.return_after_protection)
        rf.addRow("",self.return_after_manual)
        rf.addRow("Schutzzeit nach Sendeende:",self.return_guard_ms)
        rf.addRow("Maximale Rücklauflänge:",self.return_max_tail_ms)
        rf.addRow("Echter Durchgang ab:",self.return_real_passage_ms)
        rf.addRow("Wartezeit vor Wiederholungsansage:",self.return_repeat_wait_ms)
        rf.addRow("Hinweisansage verlorener Durchgang:",rr)
        rf.addRow("",lost_note)
        rf.addRow(QLabel("<b>Eskalation:</b>"))
        rf.addRow("Beobachtungszeitraum:",self.return_window_s)
        rf.addRow("Rückläufe bis Schutz:",self.return_count_limit)
        rf.addRow("",self.return_escalate)
        rf.addRow("",self.return_move_rooms)
        protection_tabs.addTab(return_page,"Selbstrücklauf")

        note=QLabel(
            "Alle Schutzfunktionen sind optional. TeamSpeak- und Mumble-spezifische "
            "Störungsräume werden in der jeweiligen Integration eingerichtet; "
            "Schutzlogik und WAV-Ansagen bleiben gemeinsam."
        )
        note.setWordWrap(True)
        outer.addWidget(note)
        self.tabs.addTab(w,"Schutz")

    def build_updates(self):
        w=QWidget(); f=QFormLayout(w)
        self.update_current=QLabel(f"Installierte Version: {VERSION}")
        self.update_latest=QLabel("Aktuelle GitHub-Version: noch nicht geprüft")
        self.update_asset=QLabel("Passendes Paket: —")
        self.update_status=QLabel(
            "FunkGateway prüft ausschließlich veröffentlichte Releases im öffentlichen "
            "GitHub-Repository MysticFire01/Funkgateway."
        )
        self.update_status.setWordWrap(True)

        self.update_check_start=QCheckBox("Beim Programmstart nach Updates suchen")
        self.update_check_start.setChecked(True)

        self.update_auto_install=QCheckBox("Nach Download automatisch installieren")
        self.update_auto_install.setChecked(True)
        self.update_auto_install.setToolTip(
            "Nach erfolgreicher SHA256-Prüfung wird der passende Installer in einem Terminal "
            "gestartet. Falls sudo benötigt wird, kann dort das Passwort eingegeben werden."
        )

        self.update_desktop_shortcut=QCheckBox("Schnellstarter auf neue Version aktualisieren")
        self.update_desktop_shortcut.setChecked(True)
        self.update_desktop_shortcut.setToolTip(
            "Nach erfolgreicher Installation wird install-desktop.sh ausgeführt und der "
            "Menü-/Schnellstarter auf den neuen Versionsordner gesetzt."
        )
        self.update_desktop_shortcut.setEnabled(True)
        self.update_auto_install.toggled.connect(self.update_desktop_shortcut.setEnabled)

        check=QPushButton("Nach Updates suchen")
        check.clicked.connect(self.check_for_updates)
        prepare=QPushButton("Update herunterladen / installieren")
        prepare.clicked.connect(self.prepare_update)
        self.update_prepare_btn=prepare
        self.update_prepare_btn.setEnabled(False)

        release=QPushButton("GitHub-Releases öffnen")
        release.clicked.connect(lambda:webbrowser.open("https://github.com/MysticFire01/Funkgateway/releases"))

        note=QLabel(
            "Sicherheit: Ein Update startet nur, wenn Gateway/PTT nicht aktiv sind. "
            "Das ZIP wird per SHA256 geprüft und in einen neuen Versionsordner entpackt. "
            "Ausführbare .sh-Dateien erhalten automatisch ihre Ausführungsrechte. Bei aktivierter "
            "Auto-Installation wird danach der passende Distributions-Installer in einem Terminal "
            "gestartet; sudo kann dort nach dem Passwort fragen. Optional wird install-desktop.sh "
            "ausgeführt und der Schnellstarter auf die neue Version gesetzt. Die bisherige Version "
            "wird nicht überschrieben und ~/.config/funkgateway-ui bleibt erhalten."
        ); note.setWordWrap(True)

        f.addRow("",self.update_current)
        f.addRow("",self.update_latest)
        f.addRow("",self.update_asset)
        f.addRow("",self.update_status)
        f.addRow("",self.update_check_start)
        f.addRow("",self.update_auto_install)
        f.addRow("",self.update_desktop_shortcut)
        f.addRow(check)
        f.addRow(prepare)
        f.addRow(release)
        f.addRow("",note)
        self.tabs.addTab(w,"Updates")

    def check_for_updates(self, quiet=False):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        try:
            release=fetch_latest_release()
            tag=str(release.get("tag_name") or "").lstrip("v")
            asset=choose_asset(release)
            self.latest_release=release
            self.latest_release_asset=asset
            self.update_latest.setText(f"Aktuelle GitHub-Version: {tag or 'unbekannt'}")
            self.update_asset.setText("Passendes Paket: " + (asset.get("name","—") if asset else "nicht gefunden"))
            if tag and is_newer(tag,VERSION):
                self.update_status.setText(f"Update verfügbar: {VERSION} → {tag}")
                self.update_prepare_btn.setEnabled(bool(asset))
                if quiet:
                    msg=QMessageBox(self)
                    msg.setIcon(QMessageBox.Icon.Information)
                    msg.setWindowTitle("Neue FunkGateway-Version")
                    msg.setText(f"Es gibt eine neue Version: {tag}\nInstalliert: {VERSION}")
                    msg.setInformativeText("Das ist neu oder wurde verbessert:\n\n" + readable_changes(release))
                    msg.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                    msg.button(QMessageBox.StandardButton.Yes).setText("Jetzt aktualisieren")
                    msg.button(QMessageBox.StandardButton.No).setText("Später")
                    if msg.exec() == QMessageBox.StandardButton.Yes:
                        if asset:
                            self.prepare_update()
                        else:
                            self.update_status.setText("Neue Version verfügbar, aber kein passendes Paket gefunden.")
                else:
                    QMessageBox.information(self,"FunkGateway Update",f"Eine neue Version ist verfügbar: {tag}\n\nDas ist neu:\n" + readable_changes(release))
            else:
                self.update_status.setText("Kein neueres veröffentlichtes Release gefunden.")
                self.update_prepare_btn.setEnabled(False)
                if not quiet:
                    QMessageBox.information(self,"FunkGateway Update","Du verwendest bereits diese oder eine neuere Version.")
        except Exception as e:
            self.latest_release=None; self.latest_release_asset=None
            self.update_prepare_btn.setEnabled(False)
            self.update_status.setText(f"Updateprüfung fehlgeschlagen: {e}")
            if not quiet:
                self.show_copyable_error("Updateprüfung",str(e))

    def prepare_update(self):
        if self.tx or self.outgoing_audio_active or self.roger_busy or self.protection_announcement_busy:
            QMessageBox.warning(
                self,"Update",
                "Update nicht möglich, solange FunkGateway sendet oder eine interne Aussendung läuft. "
                "Bitte Gateway/Sendung zuerst beenden."
            )
            return
        if self.bridge or self.rx_detector:
            QMessageBox.warning(
                self,"Update",
                "Bitte zuerst „Gateway stoppen“. Ein Update wird niemals in einen laufenden Gatewaybetrieb eingespielt."
            )
            return
        if not self.latest_release or not self.latest_release_asset:
            self.check_for_updates()
            if not self.latest_release or not self.latest_release_asset:
                return
        auto_install=bool(self.update_auto_install.isChecked())
        desktop_shortcut=bool(
            auto_install and self.update_desktop_shortcut.isChecked()
        )

        if auto_install:
            answer=QMessageBox.question(
                self,
                "Update installieren",
                "Das Update wird heruntergeladen, per SHA256 geprüft und in einen neuen "
                "Versionsordner entpackt. Anschließend wird der passende Installer in "
                "einem Terminal gestartet.\n\n"
                "Falls sudo benötigt wird, kann dort das Passwort abgefragt werden.\n"
                + (
                    "Danach wird der Schnellstarter auf die neue Version aktualisiert.\n\n"
                    if desktop_shortcut else
                    "Der Schnellstarter wird nicht verändert.\n\n"
                )
                + "Fortfahren?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return

        try:
            install_root=Path(__file__).resolve().parents[1]
            result=download_and_prepare(
                self.latest_release,
                self.latest_release_asset,
                install_root.parent
            )
            rights=len(result.get("executable_files") or [])
            self.log(
                f"Update vorbereitet: {result['asset']} -> {result['target']} "
                f"(SHA256 {result['sha256']}, Ausführungsrechte gesetzt: {rights})"
            )

            if auto_install:
                launched=launch_update_installer(
                    Path(result["target"]),
                    install_desktop=desktop_shortcut
                )
                self.update_status.setText(
                    "Update geprüft und entpackt. Installer wurde im Terminal gestartet:\n"
                    + result["target"]
                )
                self.log(
                    "Update-Installer gestartet: "
                    f"{launched['installer']} über {launched['terminal_command']}; "
                    f"Schnellstarter={'JA' if launched['desktop'] else 'NEIN'}"
                )
                QMessageBox.information(
                    self,
                    "Update-Installation gestartet",
                    "Das Update wurde erfolgreich heruntergeladen, per SHA256 geprüft und "
                    "entpackt. Die Skriptrechte wurden gesetzt.\n\n"
                    "Der Installer läuft jetzt in einem Terminal. Bitte dort eine mögliche "
                    "sudo-Passwortabfrage bestätigen.\n\n"
                    + (
                        "Nach erfolgreicher Installation wird der Schnellstarter automatisch "
                        "auf die neue Version gesetzt."
                        if desktop_shortcut else
                        "Der Schnellstarter bleibt unverändert."
                    )
                )
            else:
                self.update_status.setText(
                    "Update geprüft und vorbereitet. Neue Version liegt in:\n" + result["target"]
                )
                QMessageBox.information(
                    self,
                    "Update vorbereitet",
                    "Das Update wurde heruntergeladen, per SHA256 geprüft und in einen neuen "
                    "Versionsordner entpackt. Die Ausführungsrechte der Skripte wurden gesetzt.\n\n"
                    f"Neue Installation:\n{result['target']}\n\n"
                    "Die aktuelle Installation wurde nicht überschrieben."
                )
        except Exception as e:
            self.show_copyable_error("Update vorbereiten",str(e))
    def choose_protection_wav(self, field):
        p,_=QFileDialog.getOpenFileName(self,"Ansage-WAV wählen","","WAV (*.wav)")
        if p:
            field.setText(p); self.save_cfg()

    def _set_gateway_protection_display(self):
        if not hasattr(self,"gateway_state_big"):
            return
        if self.protection_muted:
            reason=self.protection_reason or "Schutz"
            self.gateway_state_big.setText(f"GATEWAY\nGEMUTET – {reason}")
        else:
            self.gateway_state_big.setText("FUNK-GATEWAY\nAKTIV")

    def _refresh_rx_forward_mute(self):
        native_mumble=getattr(self,"mumble_native_panel",None)
        mumble_radio_active=bool(
            native_mumble and native_mumble.client.connected
            and self._mode()=="radio_parrot"
        )
        parrot_muted=bool(
            hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked()
            and hasattr(self,"parrot_mute_voip") and self.parrot_mute_voip.isChecked()
            and not mumble_radio_active
        )
        dtmf_muted=bool(getattr(self,"dtmf_session_muted",False))
        muted=bool(self.protection_muted or self.return_guard_muted or parrot_muted or dtmf_muted)
        if self.rx_detector and hasattr(self.rx_detector,"set_output_muted"):
            self.rx_detector.set_output_muted(muted)

    def _set_rx_forward_muted(self, muted):
        # Compatibility helper used by the existing protection logic.
        if muted:
            self.return_guard_muted = self.return_guard_muted
        self._refresh_rx_forward_mute()

    def _set_tx_forward_muted(self, muted=False):
        """Mute the mixed FunkGateway_TX.monitor -> radio bridge when required.

        In Papagei mode we must mute the *whole* monitor bridge, not merely the
        TeamSpeak sink-input.  Otherwise any VoIP audio already mixed into the
        null-sink can ride along whenever PTT is keyed by Papagei/ACK/beacon.
        Internal Papagei/ACK/beacon WAVs bypass this bridge and are played
        directly to the selected radio output.
        """
        parrot_isolation=bool(
            hasattr(self,"parrot_enabled")
            and self.parrot_enabled.isChecked()
            and hasattr(self,"parrot_mute_voip")
            and self.parrot_mute_voip.isChecked()
        )
        effective=bool(muted or self.protection_muted or parrot_isolation)
        if self.bridge and hasattr(self.bridge,"set_output_muted"):
            self.bridge.set_output_muted(effective)

    def play_protection_announcement(self, path, label):
        p=Path(str(path).strip()) if str(path).strip() else None
        if not p or not p.exists():
            self.log(f"Schutzansage '{label}' nicht gesendet: keine gültige WAV gewählt.")
            return
        sink=self.target_sink.currentData()
        if not sink:
            self.log(f"Schutzansage '{label}' nicht gesendet: kein Funkgeräte-Ausgang gewählt.")
            return
        if self.protection_announcement_busy:
            self.protection_announcement_queue.append((str(p),str(label)))
            self.log(f"Schutzansage vorgemerkt: {label}")
            return
        token=None
        try:
            token=self._begin_rf_exclusive(f"Schutzansage: {label}")
            if not self.ptt: self.create_ptt()
            self.protection_announcement_busy=True
            self.active_tx_kind="protection"
            self.set_ptt(True)
            proc=subprocess.Popen(
                ["paplay",get_audio_latency().pacat_argument(),f"--device={sink}",str(p)],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL
            )
            self.protection_announcement_proc=proc
            self.log(f"Schutzansage über Funk gestartet: {label}")
            def poll():
                if proc.poll() is None:
                    QTimer.singleShot(100,poll); return
                self.protection_announcement_busy=False
                self.protection_announcement_proc=None
                if not self.outgoing_audio_active or self.protection_muted:
                    self.set_ptt(False)
                self._end_rf_exclusive(token)
                self.log(f"Schutzansage beendet: {label}")
                if self.protection_announcement_queue:
                    next_path,next_label=self.protection_announcement_queue.pop(0)
                    QTimer.singleShot(
                        350,
                        lambda p=next_path,l=next_label:self.play_protection_announcement(p,l)
                    )
            QTimer.singleShot(100,poll)
        except Exception as e:
            self.protection_announcement_busy=False
            self.protection_announcement_proc=None
            if token is not None:
                self._end_rf_exclusive(token)
            self.log(f"Schutzansage fehlgeschlagen ({label}): {e}")

    def _activate_radio_parrot_from_dtmf(self):
        """DTMF Papagei EIN wechselt in die Betriebsart Funk-Papagei."""
        # The command is decoded while its RF carrier is normally still up.
        # Mark that carrier explicitly before the mode change restarts the RX
        # detector.  Otherwise the expected stop/broken-pipe transition can
        # swallow the final RX-false edge and the execution announcement waits
        # forever on dtmf_control_rx_active.
        self.dtmf_parrot_wait_rx_free=True
        idx=self.operating_mode.findData("radio_parrot")
        if idx>=0 and self.operating_mode.currentIndex()!=idx:
            self.operating_mode.setCurrentIndex(idx)
        self.parrot_enabled.setChecked(True)

    def _activate_gateway_from_dtmf(self):
        """DTMF Papagei AUS beendet den Funk-Papagei und kehrt zum Gateway zurück."""
        # Never tear down Papagei in the middle of an internal RF transmission
        # (replay, beacon or acknowledgement).  Queue the mode change until the
        # protected transmission is completely finished.  This avoids the
        # half-initialised Gateway state that produced keyed-but-silent RF.
        token=getattr(self,"dtmf_gateway_transition_token",0)+1
        self.dtmf_gateway_transition_token=token
        self.log("DTMF: Wechsel zum Funk-Gateway vorgemerkt – warte auf freie interne Aussendung.")
        QTimer.singleShot(0,lambda t=token:self._finish_gateway_transition_from_dtmf(t))

    def _finish_gateway_transition_from_dtmf(self,token):
        if token != getattr(self,"dtmf_gateway_transition_token",0):
            return
        busy=bool(
            self.tx
            or self.outgoing_audio_active
            or getattr(self,"rf_exclusive_active",False)
            or getattr(self,"protection_announcement_busy",False)
            or getattr(self,"parrot_playing",False)
            or getattr(self,"parrot_beacon_in_progress",False)
            or getattr(self,"dtmf_session_active",False)
            or getattr(self,"dtmf_control_rx_active",False)
            or self.rx_active_since is not None
        )
        if busy:
            QTimer.singleShot(150,lambda t=token:self._finish_gateway_transition_from_dtmf(t))
            return
        # IMPORTANT: switch the operating mode FIRST.  _operating_mode_changed()
        # must still see parrot_enabled=True so it can recognise a live
        # Funk-Papagei -> Funk-Gateway transition and rebuild the RF audio
        # bridge exactly like a manual UI mode change.  Clearing the checkbox
        # first hid that transition and left AudioBridge.output_muted=True,
        # producing PTT with a silent carrier after *90#.
        idx=self.operating_mode.findData("gateway")
        if idx>=0 and self.operating_mode.currentIndex()!=idx:
            # Do not rebuild twice: the DTMF execution announcement still needs
            # exclusive RF ownership.  The final rebuild is performed only
            # after that announcement has drained and RF exclusivity is gone.
            self.dtmf_defer_gateway_reinit=True
            self.operating_mode.setCurrentIndex(idx)
        else:
            # Defensive fallback if the UI already says Gateway: synchronise
            # the flag and explicitly rebuild/unmute the bridge.
            if hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked():
                self.parrot_enabled.blockSignals(True)
                self.parrot_enabled.setChecked(False)
                self.parrot_enabled.blockSignals(False)
            self._sync_parrot_voip_playback_mute()
            self._set_tx_forward_muted(False)
            QTimer.singleShot(0,self._restart_gateway_stack_after_parrot)
        self.log("DTMF: Funk-Papagei deaktiviert – Betriebsart Funk-Gateway aktiv.")

    @staticmethod
    def _clean_dtmf_code(value):
        allowed=set("0123456789*#ABCD")
        return "".join(ch for ch in str(value).upper().replace(" ","") if ch in allowed)

    def _apply_dtmf_detector_settings(self,*_args):
        if self.rx_detector and hasattr(self.rx_detector,"configure_dtmf"):
            self.rx_detector.configure_dtmf(
                self.dtmf_enabled.isChecked(),
                self.dtmf_suppress_voip.isChecked(),
                200
            )

    def _on_dtmf_digit(self,digit):
        if not hasattr(self,"dtmf_enabled") or not self.dtmf_enabled.isChecked():
            return
        digit=str(digit).upper()
        now=time.monotonic()
        start=(self.dtmf_start_char.text().strip() or "*")[0].upper()
        end=(self.dtmf_end_char.text().strip() or "#")[0].upper()

        auth_prefix=self._clean_dtmf_code(self.dtmf_auth_prefix.text()) if hasattr(self,"dtmf_auth_prefix") else "*00*"
        auth_sensitive=bool(self.dtmf_session_active and self.dtmf_buffer.startswith(auth_prefix))
        if auth_sensitive:
            self.log("DTMF erkannt: [AUTH-Zeichen]")
        else:
            self.log(f"DTMF erkannt: {digit}")

        if not self.dtmf_session_active:
            if digit != start:
                self.dtmf_status.setText(f"DTMF: einzelnes Zeichen {digit} unterdrückt / geloggt")
                return
            self.dtmf_release_token += 1
            self.dtmf_session_active=True
            self.dtmf_control_rx_active=True
            self.dtmf_session_muted=True
            self.dtmf_buffer=digit
            self.dtmf_session_started=now
            self.dtmf_last_digit=now
            self._refresh_rx_forward_mute()
            self.dtmf_status.setText(f"DTMF: Steuersitzung aktiv – {self.dtmf_buffer}")
            self.log(f"DTMF-Steuersitzung gestartet: {digit} – Funk→VoIP stumm.")
            return

        self.dtmf_buffer += digit
        self.dtmf_last_digit=now
        self.dtmf_status.setText(f"DTMF: {self.dtmf_buffer}")

        if len(self.dtmf_buffer) > 32:
            self._finish_dtmf_session("zu viele Zeichen – verworfen")
            return

        if digit == end:
            code=self._clean_dtmf_code(self.dtmf_buffer)
            if self._is_dtmf_auth_sequence(code):
                self.log("DTMF-AUTH-Sequenz vollständig: ****")
            else:
                self.log(f"DTMF-Code vollständig: {code}")
            try:
                self._execute_dtmf_code(code)
            except Exception as e:
                # A command handler must never leave the DTMF session hanging.
                self.log(f"DTMF-Code {code}: interner Fehler bei der Ausführung: {e}")
            finally:
                self._finish_dtmf_session("Code abgeschlossen")

    def _finish_dtmf_session(self,reason):
        code=self.dtmf_buffer
        self.dtmf_session_active=False
        self.dtmf_buffer=""
        self.dtmf_session_started=None
        self.dtmf_last_digit=None
        self.dtmf_release_token += 1
        token=self.dtmf_release_token
        delay=self.dtmf_release_ms.value() if hasattr(self,"dtmf_release_ms") else 250
        self.dtmf_status.setText(f"DTMF: {reason}; VoIP-Freigabe in {delay} ms")
        self.log(f"DTMF: {reason} ({code or 'leer'}); VoIP-Freigabe nach {delay} ms.")

        def release():
            if token != self.dtmf_release_token:
                return
            if self.dtmf_session_active:
                return
            self.dtmf_session_muted=False
            self._refresh_rx_forward_mute()
            self.dtmf_status.setText("DTMF: bereit")
        QTimer.singleShot(delay,release)

    def _dtmf_tick(self,now):
        if hasattr(self,"dtmf_auth_enabled") and self.dtmf_auth_enabled.isChecked():
            if self.dtmf_auth_active_until and now >= self.dtmf_auth_active_until:
                self.dtmf_auth_active_until=0.0
                if not self.dtmf_auth_expiry_logged:
                    self.log("DTMF-AUTH: Freigabe abgelaufen.")
                    self.dtmf_auth_status.setText("AUTH: abgelaufen")
                    self.dtmf_auth_expiry_logged=True
            if self.dtmf_auth_locked_until and now >= self.dtmf_auth_locked_until:
                self.dtmf_auth_locked_until=0.0
                self.dtmf_auth_fail_count=0
                self.log("DTMF-AUTH: Sperrzeit beendet.")
                self.dtmf_auth_status.setText("AUTH: wieder bereit")

        if not getattr(self,"dtmf_session_active",False):
            return
        if self.dtmf_last_digit is not None:
            if (now-self.dtmf_last_digit)*1000 >= self.dtmf_interdigit_ms.value():
                self._finish_dtmf_session("Timeout zwischen DTMF-Zeichen – unvollständiger Code verworfen")
                return
        if self.dtmf_session_started is not None:
            if now-self.dtmf_session_started >= self.dtmf_session_max_s.value():
                self._finish_dtmf_session("maximale DTMF-Session erreicht – Code verworfen")

    @staticmethod
    def _totp_secret_bytes(secret_b32):
        text="".join(ch for ch in str(secret_b32).upper().strip() if ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
        if not text:
            return b""
        pad="="*((8-(len(text)%8))%8)
        return base64.b32decode(text+pad,casefold=True)

    def _generate_dtmf_totp_secret(self):
        if self.dtmf_totp_secret:
            answer=QMessageBox.warning(
                self,
                "DTMF-TOTP",
                "Es existiert bereits ein TOTP-Geheimnis.\n\n"
                "Wenn ein neues Geheimnis erzeugt wird, funktionieren die bisher "
                "in Google Authenticator, Aegis, 2FAS usw. gespeicherten Codes nicht mehr.\n\n"
                "Wirklich ein neues TOTP-Geheimnis erzeugen?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )
            if answer != QMessageBox.Yes:
                self.log("DTMF-TOTP: Neuerzeugung abgebrochen – vorhandenes Geheimnis bleibt erhalten.")
                return

        self.dtmf_totp_secret=base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")
        self.dtmf_totp_last_counter=-1
        self._refresh_dtmf_totp_uri()
        self.save_cfg()
        self.log("DTMF-TOTP: neues Geheimnis erzeugt.")
        QMessageBox.information(
            self,
            "DTMF-TOTP",
            "Neues TOTP-Geheimnis erzeugt.\n"
            "Die bisherige Authenticator-Einrichtung ist damit ungültig.\n"
            "Bitte die neue otpauth-URI in der Authenticator-App einrichten."
        )

    def _dtmf_totp_uri(self):
        from urllib.parse import quote
        if not self.dtmf_totp_secret:
            return ""
        issuer=self.dtmf_totp_label.text().strip() or "FunkGateway"
        account=self.dtmf_totp_account.text().strip() or "DTMF"
        label=f"{issuer}:{account}"
        return (
            "otpauth://totp/"+quote(label,safe="")+
            "?secret="+quote(self.dtmf_totp_secret,safe="")+
            "&issuer="+quote(issuer,safe="")+
            f"&digits={self.dtmf_totp_digits.value()}&period={self.dtmf_totp_period.value()}&algorithm=SHA1"
        )

    def _refresh_dtmf_totp_uri(self):
        self.dtmf_totp_secret_view.setText(self.dtmf_totp_secret)
        self.dtmf_totp_uri_view.setText(self._dtmf_totp_uri())

    def _copy_dtmf_totp_uri(self):
        uri=self._dtmf_totp_uri()
        if not uri:
            QMessageBox.warning(self,"DTMF-TOTP","Bitte zuerst ein TOTP-Geheimnis erzeugen.")
            return
        QApplication.clipboard().setText(uri)
        self.log("DTMF-TOTP: otpauth-URI in die Zwischenablage kopiert.")

    def _show_dtmf_totp_qr(self):
        uri=self._dtmf_totp_uri()
        if not uri:
            QMessageBox.warning(self,"DTMF-TOTP","Bitte zuerst ein TOTP-Geheimnis erzeugen.")
            return

        qrencode=shutil.which("qrencode")
        if not qrencode:
            QMessageBox.critical(
                self,
                "DTMF-TOTP",
                "Der QR-Code kann nicht erzeugt werden, weil 'qrencode' fehlt.\n\n"
                "Unter Ubuntu/Debian installieren mit:\n"
                "sudo apt install qrencode"
            )
            self.log("DTMF-TOTP: QR-Code nicht erzeugt – qrencode fehlt.")
            return

        try:
            qr_dir=CFG_DIR / "totp"
            qr_dir.mkdir(parents=True,exist_ok=True)
            qr_path=qr_dir / "funkgateway-totp-qr.png"
            subprocess.run(
                [qrencode,"-o",str(qr_path),"-s","8","-m","2",uri],
                check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,
                text=True,timeout=10
            )

            pix=QPixmap(str(qr_path))
            if pix.isNull():
                raise RuntimeError("QR-PNG konnte nicht geladen werden")

            dlg=QDialog(self)
            dlg.setWindowTitle("FunkGateway – TOTP QR-Code")
            layout=QVBoxLayout(dlg)
            info=QLabel(
                "Diesen QR-Code mit Google Authenticator, Aegis, 2FAS, "
                "Microsoft Authenticator oder einer anderen TOTP-App scannen."
            )
            info.setWordWrap(True)
            layout.addWidget(info)
            image_label=QLabel()
            image_label.setAlignment(Qt.AlignCenter)
            image_label.setPixmap(pix)
            layout.addWidget(image_label)
            warn=QLabel(
                "Wichtig: Der QR-Code enthält das geheime TOTP-Schlüsselmaterial. "
                "Nicht weitergeben oder öffentlich speichern."
            )
            warn.setWordWrap(True)
            layout.addWidget(warn)
            buttons=QDialogButtonBox(QDialogButtonBox.Close)
            buttons.rejected.connect(dlg.reject)
            layout.addWidget(buttons)
            dlg.adjustSize()
            self.log("DTMF-TOTP: QR-Code angezeigt.")
            dlg.exec()
        except subprocess.CalledProcessError as e:
            err=(e.stderr or "").strip()
            self.log(f"DTMF-TOTP: QR-Code-Erzeugung fehlgeschlagen: {err or e}")
            QMessageBox.critical(self,"DTMF-TOTP",f"QR-Code konnte nicht erzeugt werden:\n{err or e}")
        except Exception as e:
            self.log(f"DTMF-TOTP: QR-Code-Anzeige fehlgeschlagen: {e}")
            QMessageBox.critical(self,"DTMF-TOTP",f"QR-Code konnte nicht angezeigt werden:\n{e}")

    def _totp_code_for_counter(self,counter):
        secret=self._totp_secret_bytes(self.dtmf_totp_secret)
        if not secret:
            return None
        digest=hmac.new(secret,struct.pack(">Q",int(counter)),hashlib.sha1).digest()
        off=digest[-1]&0x0F
        binary=((digest[off]&0x7F)<<24)|((digest[off+1]&0xFF)<<16)|((digest[off+2]&0xFF)<<8)|(digest[off+3]&0xFF)
        digits=self.dtmf_totp_digits.value()
        return str(binary%(10**digits)).zfill(digits)

    def _verify_dtmf_totp(self,code):
        code=str(code)
        if not self.dtmf_totp_secret or not code.isdigit() or len(code)!=self.dtmf_totp_digits.value():
            return False,None
        period=max(1,self.dtmf_totp_period.value())
        current=int(time.time()//period)
        offsets=[0]
        for i in range(1,self.dtmf_totp_window.value()+1):
            offsets.extend([-i,i])
        for off in offsets:
            counter=current+off
            expected=self._totp_code_for_counter(counter)
            if expected and hmac.compare_digest(expected,code):
                if counter<=self.dtmf_totp_last_counter:
                    return False,"replay"
                return True,counter
        return False,None

    def _set_dtmf_auth_pin_from_ui(self):
        pin=self.dtmf_auth_pin_edit.text().strip()
        if not pin.isdigit() or not (3 <= len(pin) <= 12):
            QMessageBox.warning(self,"DTMF-AUTH","Der PIN muss aus 3 bis 12 Ziffern bestehen.")
            return
        salt=secrets.token_hex(16)
        digest=hashlib.pbkdf2_hmac("sha256",pin.encode("utf-8"),bytes.fromhex(salt),120000)
        self.dtmf_auth_pin_salt=salt
        self.dtmf_auth_pin_hash=digest.hex()
        self.dtmf_auth_pin_edit.clear()
        self.dtmf_auth_fail_count=0
        self.dtmf_auth_locked_until=0.0
        self.dtmf_auth_active_until=0.0
        self.dtmf_auth_status.setText("AUTH: PIN gesetzt; noch nicht angemeldet")
        self.save_cfg()
        self.log("DTMF-AUTH: neuer PIN gespeichert (nicht im Klartext).")

    def _dtmf_auth_pin_ok(self,pin):
        if not self.dtmf_auth_pin_salt or not self.dtmf_auth_pin_hash:
            return False
        try:
            got=hashlib.pbkdf2_hmac(
                "sha256",str(pin).encode("utf-8"),
                bytes.fromhex(self.dtmf_auth_pin_salt),120000
            ).hex()
            return hmac.compare_digest(got,self.dtmf_auth_pin_hash)
        except Exception:
            return False

    def _dtmf_auth_is_active(self):
        if not self.dtmf_auth_enabled.isChecked():
            return True
        return bool(self.dtmf_auth_active_until and time.monotonic() < self.dtmf_auth_active_until)

    def _is_dtmf_auth_sequence(self,code):
        code=self._clean_dtmf_code(code)
        prefix=self._clean_dtmf_code(self.dtmf_auth_prefix.text())
        logout=self._clean_dtmf_code(self.dtmf_auth_logout_code.text())
        return bool((prefix and code.startswith(prefix)) or (logout and code==logout))

    def _dtmf_auth_radio_message(self,path,label):
        path=str(path or "").strip()
        if not path:
            return
        if not Path(path).is_file():
            self.log(f"DTMF-AUTH-Ansage '{label}' nicht gesendet: Datei fehlt: {path}")
            return
        delay=max(300,self.dtmf_release_ms.value()+100)
        QTimer.singleShot(delay,lambda p=path,l=label:self._send_dtmf_ack(p,l))

    def _handle_dtmf_auth_code(self,code,test_only=False):
        code=self._clean_dtmf_code(code)
        prefix=self._clean_dtmf_code(self.dtmf_auth_prefix.text())
        logout=self._clean_dtmf_code(self.dtmf_auth_logout_code.text())
        end=(self.dtmf_end_char.text().strip() or "#")[0].upper()

        if logout and code==logout:
            if test_only:
                self.log("DTMF-Test: AUTH würde beendet.")
                return True
            self.dtmf_auth_active_until=0.0
            self.dtmf_auth_expiry_logged=False
            self.dtmf_auth_status.setText("AUTH: beendet")
            self.log("DTMF-AUTH: manuell beendet.")
            return True

        if not prefix or not code.startswith(prefix) or not code.endswith(end):
            return False

        if test_only:
            self.log("DTMF-Test: AUTH-Sequenz erkannt; PIN wird im Test nicht geprüft.")
            return True

        now=time.monotonic()
        if self.dtmf_auth_locked_until and now < self.dtmf_auth_locked_until:
            rest=max(1,int(self.dtmf_auth_locked_until-now))
            self.log(f"DTMF-AUTH: Anmeldung während Sperrzeit abgewiesen ({rest} s Rest).")
            self.dtmf_auth_status.setText(f"AUTH: gesperrt – noch {rest} s")
            self._dtmf_auth_radio_message(self.dtmf_auth_failed_wav.text(),"AUTH fehlgeschlagen")
            return True

        method=self.dtmf_auth_method.currentData() or "pin"
        if method=="totp" and not self.dtmf_totp_secret:
            self.log("DTMF-AUTH: kein TOTP-Geheimnis konfiguriert – Anmeldung abgewiesen.")
            self.dtmf_auth_status.setText("AUTH: kein TOTP-Geheimnis")
            self._dtmf_auth_radio_message(self.dtmf_auth_failed_wav.text(),"AUTH fehlgeschlagen")
            return True
        if method=="pin" and not self.dtmf_auth_pin_hash:
            self.log("DTMF-AUTH: kein PIN konfiguriert – Anmeldung abgewiesen.")
            self.dtmf_auth_status.setText("AUTH: kein PIN konfiguriert")
            self._dtmf_auth_radio_message(self.dtmf_auth_failed_wav.text(),"AUTH fehlgeschlagen")
            return True

        auth_value=code[len(prefix):-1]
        verified=False
        replay=False
        accepted_counter=None
        if method=="totp":
            ok,info=self._verify_dtmf_totp(auth_value)
            verified=bool(ok)
            replay=(info=="replay")
            if verified:
                accepted_counter=int(info)
        else:
            verified=self._dtmf_auth_pin_ok(auth_value)

        if verified:
            if accepted_counter is not None:
                self.dtmf_totp_last_counter=accepted_counter
            self.dtmf_auth_fail_count=0
            self.dtmf_auth_locked_until=0.0
            self.dtmf_auth_active_until=now+self.dtmf_auth_valid_s.value()
            self.dtmf_auth_expiry_logged=False
            method_label="TOTP" if method=="totp" else "PIN"
            self.dtmf_auth_status.setText(f"AUTH: {method_label} erfolgreich – {self.dtmf_auth_valid_s.value()} s")
            self.log(f"DTMF-AUTH ({method_label}): erfolgreich – Freigabe für {self.dtmf_auth_valid_s.value()} s.")
            self._dtmf_auth_radio_message(self.dtmf_auth_success_wav.text(),"AUTH erfolgreich")
            self.save_cfg()
            return True

        self.dtmf_auth_fail_count += 1
        if replay:
            self.log("DTMF-AUTH (TOTP): bereits benutzter Zeitschritt – Replay abgewiesen.")
            self.dtmf_auth_status.setText("AUTH: TOTP bereits benutzt")
        else:
            self.log(f"DTMF-AUTH ({'TOTP' if method=='totp' else 'PIN'}): Anmeldung fehlgeschlagen.")
        if self.dtmf_auth_fail_count >= self.dtmf_auth_max_attempts.value():
            self.dtmf_auth_locked_until=now+self.dtmf_auth_lockout_s.value()
            self.dtmf_auth_fail_count=0
            self.dtmf_auth_status.setText(f"AUTH: {self.dtmf_auth_lockout_s.value()} s gesperrt")
            self.log(f"DTMF-AUTH: zu viele Fehlversuche – {self.dtmf_auth_lockout_s.value()} s gesperrt.")
        else:
            self.dtmf_auth_status.setText("AUTH: Anmeldung fehlgeschlagen")
        self._dtmf_auth_radio_message(self.dtmf_auth_failed_wav.text(),"AUTH fehlgeschlagen")
        return True

    def _dtmf_auth_required_for_fixed(self,label):
        mapping={
            "Papagei EIN":self.dtmf_auth_req_parrot,
            "VoIP-Betrieb":self.dtmf_auth_req_voip,
            "TeamSpeak MUTE":self.dtmf_auth_req_ts_mute,
            "TeamSpeak UNMUTE":self.dtmf_auth_req_ts_unmute,
            "TeamSpeak DEAF":self.dtmf_auth_req_ts_deaf,
            "TeamSpeak UNDEAF":self.dtmf_auth_req_ts_undeaf,
            "Mumble MUTE":self.dtmf_auth_req_mumble_mute,
            "Mumble UNMUTE":self.dtmf_auth_req_mumble_unmute,
            "Mumble DEAF":self.dtmf_auth_req_mumble_deaf,
            "Mumble UNDEAF":self.dtmf_auth_req_mumble_undeaf,
        }
        cb=mapping.get(label)
        return bool(cb and cb.isChecked())

    def _deny_dtmf_for_auth(self,code,label):
        self.log(f"DTMF-Code {code} → {label}: AUTH erforderlich – keine Aktion.")
        self.dtmf_status.setText(f"DTMF: AUTH erforderlich für {label}")
        self.dtmf_auth_status.setText("AUTH: erforderlich")
        self._dtmf_auth_radio_message(self.dtmf_auth_required_wav.text(),"AUTH erforderlich")
        return False

    def _dtmf_fixed_actions(self):
        return [
            (self._clean_dtmf_code(self.dtmf_code_parrot_on.text()),"Papagei EIN",self._activate_radio_parrot_from_dtmf,"parrot"),
            (self._clean_dtmf_code(self.dtmf_code_voip_on.text()),"VoIP-Betrieb",self._activate_gateway_from_dtmf,"voip"),
            (self._clean_dtmf_code(self.dtmf_code_ts_mute.text()),"TeamSpeak MUTE",lambda:self._dtmf_ts_mute(True),"default"),
            (self._clean_dtmf_code(self.dtmf_code_ts_unmute.text()),"TeamSpeak UNMUTE",lambda:self._dtmf_ts_mute(False),"default"),
            (self._clean_dtmf_code(self.dtmf_code_ts_deaf.text()),"TeamSpeak DEAF",lambda:self._dtmf_ts_deaf(True),"default"),
            (self._clean_dtmf_code(self.dtmf_code_ts_undeaf.text()),"TeamSpeak UNDEAF",lambda:self._dtmf_ts_deaf(False),"default"),
            (self._clean_dtmf_code(self.dtmf_code_mumble_mute.text()),"Mumble MUTE",lambda:self._dtmf_mumble_mute(True),"default"),
            (self._clean_dtmf_code(self.dtmf_code_mumble_unmute.text()),"Mumble UNMUTE",lambda:self._dtmf_mumble_mute(False),"default"),
            (self._clean_dtmf_code(self.dtmf_code_mumble_deaf.text()),"Mumble DEAF",lambda:self._dtmf_mumble_deaf(True),"default"),
            (self._clean_dtmf_code(self.dtmf_code_mumble_undeaf.text()),"Mumble UNDEAF",lambda:self._dtmf_mumble_deaf(False),"default"),
        ]

    def _execute_dtmf_code(self,code,test_only=False):
        code=self._clean_dtmf_code(code)
        if not code:
            self.log("DTMF: leerer Code – keine Aktion.")
            return False

        if self.dtmf_auth_enabled.isChecked() and self._is_dtmf_auth_sequence(code):
            return self._handle_dtmf_auth_code(code,test_only=test_only)

        matches=[]
        for configured,label,func,ack_kind in self._dtmf_fixed_actions():
            if configured and configured == code:
                matches.append((label,func,ack_kind,self._dtmf_auth_required_for_fixed(label)))

        for i,(edit,combo) in enumerate(self.dtmf_ts_room_rows,1):
            configured=self._clean_dtmf_code(edit.text())
            cid=combo.currentData()
            if configured and configured == code and cid is not None:
                name=combo.currentText().split("  (CID",1)[0]
                matches.append((f"TeamSpeak Raum {name}",lambda cid=int(cid),name=name:self._dtmf_move_ts_room(cid,name),"default",self.dtmf_ts_room_auth[i-1].isChecked()))

        for i,(edit,combo) in enumerate(self.dtmf_mumble_room_rows,1):
            configured=self._clean_dtmf_code(edit.text())
            cid=combo.currentData()
            if configured and configured == code and cid is not None:
                name=combo.currentText().split("  (CID",1)[0]
                matches.append((f"Mumble Raum {name}",lambda cid=int(cid),name=name:self._dtmf_move_mumble_room(cid,name),"default",self.dtmf_mumble_room_auth[i-1].isChecked()))

        if not matches:
            self.log(f"DTMF-Code {code}: unbekannt – keine Aktion.")
            self.dtmf_status.setText(f"DTMF: unbekannter Code {code}")
            return False
        if len(matches) > 1:
            labels=", ".join(x[0] for x in matches)
            self.log(f"DTMF-Code {code}: mehrdeutig ({labels}) – aus Sicherheitsgründen keine Aktion.")
            self.dtmf_status.setText(f"DTMF: Code {code} ist mehrfach vergeben")
            return False

        label,func,ack_kind,requires_auth=matches[0]
        if test_only:
            auth_txt=" / AUTH erforderlich" if requires_auth and self.dtmf_auth_enabled.isChecked() else ""
            self.log(f"DTMF-Test {code}: würde ausführen → {label}{auth_txt}")
            self.dtmf_status.setText(f"DTMF-Test: {code} → {label}{auth_txt}")
            return True
        if self.dtmf_auth_enabled.isChecked() and requires_auth and not self._dtmf_auth_is_active():
            return self._deny_dtmf_for_auth(code,label)
        try:
            func()
            self.log(f"DTMF-Code {code} → {label}")
            self.dtmf_status.setText(f"DTMF: {code} → {label}")
            self.save_cfg()
            self._schedule_dtmf_ack(label,ack_kind)
            return True
        except Exception as e:
            self.log(f"DTMF-Code {code}: Aktion '{label}' fehlgeschlagen: {e}")
            self.dtmf_status.setText(f"DTMF-Fehler: {label}: {e}")
            return False

    def _dtmf_ack_path(self,kind):
        if kind=="parrot":
            return self.dtmf_ack_parrot_wav.text().strip()
        if kind=="voip":
            return self.dtmf_ack_voip_wav.text().strip()
        return self.dtmf_ack_default_wav.text().strip()

    def _schedule_dtmf_ack(self,label,kind):
        if not self.dtmf_ack_enabled.isChecked():
            return
        path=self._dtmf_ack_path(kind)
        if not path:
            self.log(f"DTMF-Vollzugsmeldung für '{label}' nicht gesendet: keine WAV hinterlegt.")
            return
        if not Path(path).is_file():
            self.log(f"DTMF-Vollzugsmeldung für '{label}' nicht gesendet: Datei fehlt: {path}")
            return

        generation=None
        if kind in ("parrot","voip"):
            # Mode changes supersede older pending mode confirmations.
            self.dtmf_mode_ack_generation += 1
            generation=self.dtmf_mode_ack_generation
            self.dtmf_mode_ack_pending=True
            if kind=="parrot":
                self._abort_parrot_recording_for_dtmf_ack()

        delay=max(300,self.dtmf_release_ms.value()+100)
        self.log(f"DTMF-Vollzugsmeldung vorgemerkt: {label} in {delay} ms.")
        QTimer.singleShot(
            delay,
            lambda p=path,l=label,k=kind,g=generation:self._send_dtmf_ack(p,l,k,g)
        )

    def _send_dtmf_ack(self,path,label,kind=None,generation=None):
        if kind in ("parrot","voip") and generation != self.dtmf_mode_ack_generation:
            self.dtmf_ack_waiting_labels.discard(label)
            self.log(f"DTMF-Vollzugsmeldung '{label}' verworfen: neuerer Betriebsart-Befehl liegt vor.")
            return
        if self.protection_muted:
            if kind in ("parrot","voip") and generation == self.dtmf_mode_ack_generation:
                self.dtmf_mode_ack_pending=False
            self.log(f"DTMF-Vollzugsmeldung '{label}' entfällt: Gateway-Schutz ist aktiv.")
            return
        # Wait only on real live activity.  rx_was_active is intentionally not
        # used here because it can remain sticky after a control transmission.
        if kind in ("parrot","voip") and generation == self.dtmf_mode_ack_generation:
            # A mode confirmation has priority over a Papagei cycle.  A stale
            # recording must never postpone "Papagei aktiv"/"Gateway aktiv".
            if getattr(self,"parrot_recording",False) or getattr(self,"parrot_guard_buffering",False):
                self._abort_parrot_recording_for_dtmf_ack()

        busy=bool(
            self.tx
            or self.outgoing_audio_active
            or self.rx_active_since is not None
            or getattr(self,"dtmf_control_rx_active",False)
            or getattr(self,"dtmf_session_active",False)
            or getattr(self,"return_guard_candidate",False)
            or (
                kind not in ("parrot","voip")
                and (
                    getattr(self,"parrot_recording",False)
                    or getattr(self,"parrot_cycle_active",False)
                )
            )
        )
        if busy:
            if label not in self.dtmf_ack_waiting_labels:
                self.dtmf_ack_waiting_labels.add(label)
                self.log(f"DTMF-Vollzugsmeldung '{label}' wartet auf Funkende/freie Aussendung.")
            QTimer.singleShot(
                250,
                lambda p=path,l=label,k=kind,g=generation:self._send_dtmf_ack(p,l,k,g)
            )
            return

        if label in self.dtmf_ack_waiting_labels:
            self.dtmf_ack_waiting_labels.discard(label)
            self.log(f"DTMF-Vollzugsmeldung '{label}': Kanal frei – sende Bestätigung.")
        protection_token=None
        try:
            protection_token=self._begin_rf_exclusive(f"DTMF-Vollzugsmeldung: {label}")
            self.outgoing_audio_active=True
            if hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked():
                with self.parrot_capture_lock:
                    self.parrot_prebuffer.clear()
            # DTMF acknowledgement is its own TX reason.  The return-guard
            # selector maps it to the same checkbox that was used previously,
            # so behavior stays unchanged while the log becomes accurate.
            self.active_tx_kind="dtmf_ack"
            self.set_ptt(True)
            self.log(f"DTMF-Vollzugsmeldung: PTT EIN → {label}")
            lead=max(0,self.parrot_lead_ms.value() if hasattr(self,"parrot_lead_ms") else 500)
            ack_proc={"proc":None,"finished":False}

            def finish():
                if ack_proc["finished"]:
                    return
                ack_proc["finished"]=True
                try:
                    if self.tx:
                        self.set_ptt(False)
                finally:
                    self.outgoing_audio_active=False
                    if hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked():
                        with self.parrot_capture_lock:
                            self.parrot_prebuffer.clear()
                    if kind in ("parrot","voip") and generation == self.dtmf_mode_ack_generation:
                        self.dtmf_mode_ack_pending=False
                    if protection_token is not None:
                        self._end_rf_exclusive(protection_token)
                    self.log(f"DTMF-Vollzugsmeldung beendet: {label}")
                    # Test 19: the DTMF *90# mode change can rebuild the
                    # Gateway stack before its execution announcement starts.
                    # The announcement then temporarily takes exclusive RF
                    # ownership and may leave the already-running VoIP->RF
                    # bridge keyed but silent afterwards.  Rebuild once more
                    # only after the VoIP-mode acknowledgement has completely
                    # drained, PTT is off and RF exclusivity has been released.
                    if kind == "voip" and self._mode() == "gateway":
                        self.dtmf_defer_gateway_reinit=False
                        self.log("DTMF VoIP-Betrieb: Vollzugsmeldung beendet – Gateway-Audioweg wird einmalig abschließend neu initialisiert.")
                        QTimer.singleShot(0,self._restart_gateway_stack_after_parrot)

            def wait_for_audio_end():
                proc=ack_proc["proc"]
                if proc is None:
                    QTimer.singleShot(100,wait_for_audio_end)
                    return

                rc=proc.poll()
                if rc is None:
                    QTimer.singleShot(100,wait_for_audio_end)
                    return

                if rc == 0:
                    self.log(f"DTMF-Vollzugsmeldung WAV beendet: {label}")
                else:
                    self.log(f"DTMF-Vollzugsmeldung WAV-Player beendet mit Exit-Code {rc}: {label}")

                # paplay may finish before all audio buffered in the virtual
                # PipeWire/PulseAudio path has physically left the RF output.
                # Keep PTT keyed for a configurable drain tail.
                tail=max(0,self.dtmf_ack_tail_ms.value() if hasattr(self,"dtmf_ack_tail_ms") else 2500)
                self.log(f"DTMF-Vollzugsmeldung: WAV-Player fertig – PTT-Nachlauf {tail} ms.")
                QTimer.singleShot(tail,finish)

            def play():
                try:
                    ack_proc["proc"]=self.play_to_virtual(path,kind="dtmf_ack")
                    self.log(f"DTMF-Vollzugsmeldung Wiedergabe gestartet: {label}")
                    QTimer.singleShot(100,wait_for_audio_end)
                except Exception as e:
                    self.log(f"DTMF-Vollzugsmeldung '{label}' fehlgeschlagen: {e}")
                    QTimer.singleShot(500,finish)

            QTimer.singleShot(lead,play)
        except Exception as e:
            self.outgoing_audio_active=False
            if self.tx:
                self.set_ptt(False)
            if protection_token is not None:
                self._end_rf_exclusive(protection_token)
            if kind in ("parrot","voip") and generation == self.dtmf_mode_ack_generation:
                self.dtmf_mode_ack_pending=False
            if kind == "voip" and self._mode() == "gateway":
                # Fail safe: even if the execution announcement itself cannot
                # start, release the deferred DTMF transition and rebuild the
                # normal VoIP->RF bridge once.
                self.dtmf_defer_gateway_reinit=False
                QTimer.singleShot(0,self._restart_gateway_stack_after_parrot)
            self.log(f"DTMF-Vollzugsmeldung '{label}' konnte nicht gestartet werden: {e}")

    def _dtmf_ts_mute(self,enabled):
        if not self.ts_enabled.isChecked():
            raise RuntimeError("TeamSpeak-Modul ist ausgeschaltet")
        self._configure_teamspeak()
        self.ts_client.set_input_muted(bool(enabled))

    def _dtmf_ts_deaf(self,enabled):
        if not self.ts_enabled.isChecked():
            raise RuntimeError("TeamSpeak-Modul ist ausgeschaltet")
        self._configure_teamspeak()
        self.ts_client.set_output_muted(bool(enabled))

    def _dtmf_mumble_mute(self,enabled):
        if not self.mumble_enabled.isChecked():
            raise RuntimeError("Mumble-Modul ist ausgeschaltet")
        if not self.mumble_local.running():
            raise RuntimeError("Mumble-Client ist nicht gestartet")
        self.mumble_local.set_muted(bool(enabled))

    def _dtmf_mumble_deaf(self,enabled):
        if not self.mumble_enabled.isChecked():
            raise RuntimeError("Mumble-Modul ist ausgeschaltet")
        if not self.mumble_local.running():
            raise RuntimeError("Mumble-Client ist nicht gestartet")
        self.mumble_local.set_deaf(bool(enabled))

    def _dtmf_move_ts_room(self,cid,name):
        if not self.ts_enabled.isChecked():
            raise RuntimeError("TeamSpeak-Modul ist ausgeschaltet")
        self._configure_teamspeak()
        self.ts_client.move_self(int(cid))
        self.log(f"DTMF: TeamSpeak Gateway in '{name}' (CID {cid}) verschoben.")

    def _dtmf_move_mumble_room(self,cid,name):
        if not self.mumble_enabled.isChecked():
            raise RuntimeError("Mumble-Modul ist ausgeschaltet")
        mode=self.mumble_ice_mode.currentData()
        if mode == "bridge":
            raise RuntimeError("Mumble-Bridge erlaubt absichtlich keine beliebigen DTMF-Raumwechsel")
        if mode not in ("direct","ssh"):
            raise RuntimeError("Für freie Mumble-Raumwechsel muss direktes Ice oder Ice über SSH eingerichtet sein")
        read=self.mumble_read_secret.text()
        write=self.mumble_write_secret.text()
        if not read or not write:
            raise RuntimeError("Mumble Ice Read- und Write-Secret werden für den Raumwechsel benötigt")
        host,port=self._mumble_ice_endpoint()
        gateway=self._mumble_gateway_name_value()
        self._begin_mumble_room_change_guard(8.0)
        old=self.mumble_ice.move_gateway(
            host,port,self.mumble_slice.text(),read,write,gateway,int(cid),
            self.mumble_ice_server_id.value()
        )
        self.log(f"DTMF: Mumble Gateway verschoben: CID {old} → {cid} ({name}).")

    @staticmethod
    def _fill_dtmf_room_combos(rows,channels,system):
        for edit,combo in rows:
            old=combo.currentData()
            old_text=combo.currentText()
            combo.clear()
            found=-1
            for item in channels:
                if system=="ts":
                    cid,name=item
                    text=f"{name}  (CID {cid})"
                else:
                    cid,name,parent=item
                    text=f"{name}  (CID {cid}, Parent {parent})"
                combo.addItem(text,int(cid))
                if old is not None and int(old)==int(cid):
                    found=combo.count()-1
            if found >= 0:
                combo.setCurrentIndex(found)
            elif old is not None:
                combo.addItem(old_text or f"Gespeicherter Raum CID {old}",int(old))
                combo.setCurrentIndex(combo.count()-1)
            elif not channels:
                combo.addItem(f"Keine {system.upper()}-Räume geladen",None)

    def refresh_dtmf_room_lists(self):
        # TeamSpeak
        try:
            self._configure_teamspeak()
            ts_channels=self.ts_client.channels()
            self._fill_dtmf_room_combos(self.dtmf_ts_room_rows,ts_channels,"ts")
            self.log(f"DTMF: TeamSpeak-Raumliste geladen ({len(ts_channels)} Räume).")
        except Exception as e:
            self.log(f"DTMF: TeamSpeak-Raumliste nicht verfügbar: {e}")

        # Mumble
        try:
            mode=self.mumble_ice_mode.currentData()
            if mode == "bridge":
                self.log("DTMF: Mumble-Bridge – freie Raumliste absichtlich nicht verfügbar.")
                self._fill_dtmf_room_combos(self.dtmf_mumble_room_rows,[],"mumble")
                return
            if mode not in ("direct","ssh"):
                raise RuntimeError("direktes Ice/SSH ist nicht eingerichtet")
            read=self.mumble_read_secret.text()
            if not read:
                raise RuntimeError("Ice Read-Secret fehlt")
            host,port=self._mumble_ice_endpoint()
            channels=self.mumble_ice.channels(
                host,port,self.mumble_slice.text(),read,self.mumble_ice_server_id.value()
            )
            self.mumble_channels=channels
            self._fill_dtmf_room_combos(self.dtmf_mumble_room_rows,channels,"mumble")
            self.log(f"DTMF: Mumble-Raumliste geladen ({len(channels)} Räume).")
        except Exception as e:
            self.log(f"DTMF: Mumble-Raumliste nicht verfügbar: {e}")

    def _dtmf_print_rows(self):
        """Return all configured DTMF entries in a stable printable order."""
        rows=[
            ("Betriebsart","Papagei EIN",self.dtmf_code_parrot_on.text(),""),
            ("Betriebsart","Normaler VoIP-Betrieb",self.dtmf_code_voip_on.text(),""),
            ("TeamSpeak","Mikrofon MUTE",self.dtmf_code_ts_mute.text(),"lokaler Gateway-Client"),
            ("TeamSpeak","Mikrofon UNMUTE",self.dtmf_code_ts_unmute.text(),"lokaler Gateway-Client"),
            ("TeamSpeak","DEAF / Ausgabe stumm",self.dtmf_code_ts_deaf.text(),"lokaler Gateway-Client"),
            ("TeamSpeak","UNDEAF",self.dtmf_code_ts_undeaf.text(),"lokaler Gateway-Client"),
            ("Mumble","MUTE",self.dtmf_code_mumble_mute.text(),"lokaler Gateway-Client"),
            ("Mumble","UNMUTE",self.dtmf_code_mumble_unmute.text(),"lokaler Gateway-Client"),
            ("Mumble","DEAF",self.dtmf_code_mumble_deaf.text(),"lokaler Gateway-Client"),
            ("Mumble","UNDEAF",self.dtmf_code_mumble_undeaf.text(),"lokaler Gateway-Client"),
        ]

        for i,(edit,combo) in enumerate(self.dtmf_ts_room_rows,1):
            target=combo.currentText().strip()
            if combo.currentData() is not None:
                target=f"{target}"
            elif not target or "laden" in target.lower() or "keine " in target.lower():
                target="kein Ziel gewählt"
            rows.append(("TeamSpeak Raumwechsel",f"Raumplatz {i}",edit.text(),target))

        for i,(edit,combo) in enumerate(self.dtmf_mumble_room_rows,1):
            target=combo.currentText().strip()
            if combo.currentData() is not None:
                target=f"{target}"
            elif not target or "laden" in target.lower() or "keine " in target.lower():
                target="kein Ziel gewählt"
            rows.append(("Mumble Raumwechsel",f"Raumplatz {i}",edit.text(),target))

        return rows

    def export_dtmf_codes_pdf(self):
        """Create a compact A4 sheet with every currently configured DTMF code."""
        default_name=f"FunkGateway-DTMF-Codes-{VERSION}.pdf"
        path,_=QFileDialog.getSaveFileName(
            self,
            "DTMF-Code-Liste als PDF speichern",
            str(Path.home()/default_name),
            "PDF-Datei (*.pdf)"
        )
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"

        start=html.escape((self.dtmf_start_char.text().strip() or "*")[:1])
        end=html.escape((self.dtmf_end_char.text().strip() or "#")[:1])
        generated=datetime.now().strftime("%d.%m.%Y %H:%M")

        rows_html=[]
        for group,action,code,target in self._dtmf_print_rows():
            cleaned=self._clean_dtmf_code(code)
            shown=html.escape(cleaned) if cleaned else "<i>nicht belegt</i>"
            target_html=html.escape(str(target)) if target else ""
            rows_html.append(
                "<tr>"
                f"<td>{html.escape(group)}</td>"
                f"<td>{html.escape(action)}</td>"
                f"<td class='code'>{shown}</td>"
                f"<td>{target_html}</td>"
                "</tr>"
            )

        doc_html=f"""
        <html>
        <head>
        <meta charset="utf-8">
        <style>
          body {{ font-family: sans-serif; font-size: 9.5pt; color: #111; }}
          h1 {{ font-size: 18pt; margin-bottom: 2px; }}
          h2 {{ font-size: 11pt; margin-top: 0; color: #444; }}
          .meta {{ margin: 8px 0 12px 0; padding: 7px; background: #f1f1f1; }}
          table {{ width: 100%; border-collapse: collapse; }}
          th {{ background: #dedede; font-weight: bold; padding: 5px; border: 1px solid #777; }}
          td {{ padding: 5px; border: 1px solid #999; vertical-align: top; }}
          td.code {{ font-family: monospace; font-size: 11pt; font-weight: bold; text-align: center; white-space: nowrap; }}
          .small {{ font-size: 8pt; color: #555; margin-top: 10px; }}
        </style>
        </head>
        <body>
          <h1>FunkGateway - DTMF-Codeliste</h1>
          <h2>Version {html.escape(VERSION)}</h2>
          <div class="meta">
            <b>Startzeichen:</b> {start}
            &nbsp;&nbsp;&nbsp;
            <b>Abschlusszeichen:</b> {end}
            &nbsp;&nbsp;&nbsp;
            <b>Zeichen-Timeout:</b> {self.dtmf_interdigit_ms.value()} ms
            <br>
            <b>DTMF-Steuerung:</b> {"aktiv" if self.dtmf_enabled.isChecked() else "deaktiviert"}
            &nbsp;&nbsp;&nbsp;
            <b>DTMF zu VoIP unterdrücken:</b> {"ja" if self.dtmf_suppress_voip.isChecked() else "nein"}
          </div>

          <table>
            <tr>
              <th>Bereich</th>
              <th>Funktion</th>
              <th>DTMF-Code</th>
              <th>Ziel / Hinweis</th>
            </tr>
            {''.join(rows_html)}
          </table>

          <p class="small">
            Erstellt am {generated}. Die Liste entspricht den aktuell in FunkGateway
            eingestellten Codes. Nicht belegte Raumplätze werden ausdrücklich angezeigt.
          </p>
        </body>
        </html>
        """

        try:
            printer=QPrinter(QPrinter.HighResolution)
            printer.setOutputFormat(QPrinter.PdfFormat)
            printer.setOutputFileName(path)
            printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
            printer.setPageMargins(QMarginsF(10,10,10,10),QPageLayout.Unit.Millimeter)

            doc=QTextDocument()
            doc.setDocumentMargin(8)
            doc.setHtml(doc_html)
            doc.print_(printer)

            if not Path(path).exists() or Path(path).stat().st_size < 500:
                raise RuntimeError("PDF-Datei wurde nicht korrekt erzeugt")

            self.log(f"DTMF-Codeliste als PDF gespeichert: {path}")
            QMessageBox.information(
                self,
                "DTMF-Codeliste",
                f"Druckfertige DTMF-Code-Liste gespeichert:\n{path}"
            )
        except Exception as e:
            self.log(f"DTMF-PDF konnte nicht erstellt werden: {e}")
            QMessageBox.critical(
                self,
                "DTMF-Codeliste",
                f"Die PDF konnte nicht erstellt werden:\n{e}"
            )

    def _save_dtmf_room_rows(self,rows):
        result=[]
        for edit,combo in rows:
            result.append({
                "code":self._clean_dtmf_code(edit.text()),
                "cid":combo.currentData(),
                "name":combo.currentText(),
            })
        return result

    @staticmethod
    def _load_dtmf_room_rows(saved,rows,label):
        if not isinstance(saved,list):
            return
        for item,(edit,combo) in zip(saved,rows):
            if not isinstance(item,dict):
                continue
            edit.setText(str(item.get("code","")))
            cid=item.get("cid")
            name=str(item.get("name","")).strip()
            if cid is not None:
                combo.clear()
                combo.addItem(name or f"Gespeicherter {label}-Raum CID {cid}",int(cid))

    def mute_gateway(self, reason, announce_path=""):
        if self.protection_muted and self.protection_reason == reason:
            return
        self.protection_muted=True; self.protection_reason=reason; self.protection_rx_free_since=None
        self.ts_commander_wanted=False
        self._refresh_rx_forward_mute()
        self._set_tx_forward_muted(True)
        if self.ptt and not self.protection_announcement_busy:
            self.set_ptt(False)
        self._set_gateway_protection_display()
        self._set_big_rx_status(bool(self.rx_was_active))
        self.log(f"Gateway-Schutz aktiv: {reason}. Funk->Computer und normale PTT-Weitergabe gemutet.")
        if announce_path:
            QTimer.singleShot(150,lambda p=announce_path,r=reason:self.play_protection_announcement(p,r))

    def unmute_gateway(self, source="automatisch"):
        if not self.protection_muted:
            return
        old=self.protection_reason
        self.protection_muted=False; self.protection_reason=""; self.protection_unmute_due=None; self.protection_waiting_for_rx_free=False; self.protection_rx_free_since=None
        self._refresh_rx_forward_mute()
        self._set_tx_forward_muted(False)
        self.ts_commander_wanted=bool(self.rx_was_active)
        self._set_gateway_protection_display()
        self._set_big_rx_status(bool(self.rx_was_active))
        self.log(f"Gateway wieder aktiviert ({source}); vorheriger Grund: {old}.")
        if self.protection_auto_move_active and self.protect_return_channel.isChecked() and self.protection_previous_ts_channel:
            try:
                self._configure_teamspeak(); self.ts_client.move_self(self.protection_previous_ts_channel[0])
                self.log(f"TeamSpeak: zurück in vorherigen Channel '{self.protection_previous_ts_channel[1]}' verschoben.")
            except Exception as e:
                self.log(f"TeamSpeak Rückkehr in vorherigen Channel fehlgeschlagen: {e}")
        self.protection_auto_move_active=False; self.protection_previous_ts_channel=None
        self._return_mumble_after_protection()
        if self.protect_restore_wav.text().strip():
            QTimer.singleShot(150,lambda:self.play_protection_announcement(self.protect_restore_wav.text(),"Gateway wieder aktiviert"))

    def refresh_protection_channels(self):
        try:
            self._configure_teamspeak(); channels=self.ts_client.channels(); current_cid,current_name=self.ts_client.current_channel()
            self.protect_room_combo.clear(); idx=-1
            for cid,name in channels:
                self.protect_room_combo.addItem(f"{name}  (CID {cid})",cid)
                if cid == current_cid: idx=self.protect_room_combo.count()-1
            if idx >= 0: self.protect_room_combo.setCurrentIndex(idx)
            if not channels: self.protect_room_combo.addItem("Keine sichtbaren Channels gefunden",None)
            self.update_disturbance_room_status()
        except Exception as e:
            self.show_copyable_error("Störungsraum / TeamSpeak",str(e))

    def update_disturbance_room_status(self):
        try:
            self._configure_teamspeak(); key,name=self.ts_client.server_identity(); self.protection_last_ts_server_key=key
            room=self.protection_ts_rooms.get(key)
            if room:
                self.protect_room_status.setText(f"Server: {name} – Störungsraum: {room.get('name','?')} (CID {room.get('cid','?')})")
            else:
                self.protect_room_status.setText(f"Server: {name} – kein Störungsraum definiert")
        except Exception as e:
            self.protect_room_status.setText(f"Störungsraum: TeamSpeak nicht verfügbar ({e})")

    def set_selected_disturbance_room(self):
        cid=self.protect_room_combo.currentData()
        if cid is None:
            QMessageBox.information(self,"Störungsraum","Bitte zuerst einen TeamSpeak-Channel auswählen."); return
        try:
            self._configure_teamspeak(); key,server_name=self.ts_client.server_identity()
            name=self.protect_room_combo.currentText().rsplit("  (CID",1)[0]
            self.protection_ts_rooms[key]={"cid":int(cid),"name":name,"server_name":server_name}
            self.save_cfg(); self.update_disturbance_room_status()
            self.log(f"Störungsraum gespeichert: {server_name} -> {name} (CID {cid}).")
        except Exception as e: self.show_copyable_error("Störungsraum",str(e))

    def clear_disturbance_room(self):
        try:
            self._configure_teamspeak(); key,server_name=self.ts_client.server_identity()
            self.protection_ts_rooms.pop(key,None); self.save_cfg(); self.update_disturbance_room_status()
            self.log(f"Störungsraum-Zuordnung für {server_name} gelöscht.")
        except Exception as e: self.show_copyable_error("Störungsraum",str(e))

    def _auto_move_to_disturbance_room(self):
        if not self.protect_move_to_room.isChecked() or not self.ts_enabled.isChecked(): return False
        try:
            self._configure_teamspeak(); key,server_name=self.ts_client.server_identity(); room=self.protection_ts_rooms.get(key)
            if not room:
                self.log(f"Dauer-RX: kein Störungsraum für {server_name} definiert; Gateway bleibt im aktuellen Channel."); return False
            cid,name=self.ts_client.current_channel(); self.protection_previous_ts_channel=(cid,name)
            if cid != int(room["cid"]):
                self.ts_client.move_self(int(room["cid"])); self.log(f"Dauer-RX: Gateway automatisch in Störungsraum '{room['name']}' verschoben.")
            self.protection_auto_move_active=True
            return True
        except Exception as e:
            self.log(f"Dauer-RX: automatisches Verschieben in Störungsraum fehlgeschlagen: {e}")
            return False

    def _protection_tick(self, now):
        # Dauer-RX
        if self.protect_rx_enabled.isChecked() and self.rx_active_since and not self.protection_muted:
            if now-self.rx_active_since >= self.protect_rx_seconds.value():
                self.mute_gateway("Dauer-RX",self.protect_mute_wav.text())
                ts_moved=self._auto_move_to_disturbance_room()
                mumble_moved=self._auto_move_to_mumble_disturbance_room()
                if ts_moved or mumble_moved:
                    self.protection_last_room_announcement=now
                    if self.protect_room_wav.text().strip():
                        self.play_protection_announcement(
                            self.protect_room_wav.text(),
                            "Gateway im Störungsraum"
                        )
                if self.protect_auto_unmute.isChecked():
                    self.protection_unmute_due=now+self.protect_unmute_seconds.value()
                    self.protection_waiting_for_rx_free=self.protect_require_rx_free.isChecked()
        # Auto-Unmute.  A single short RX-free pulse is not sufficient.
        # In safe mode RX must stay continuously free for the configured time
        # and the measured level must remain below the dedicated protection
        # free threshold. Any new RX activity or excessive level resets the timer.
        if self.protection_muted and self.protection_reason in ("Dauer-RX","Selbstrücklauf") and self.protection_unmute_due and now >= self.protection_unmute_due:
            if not self.protection_waiting_for_rx_free:
                self.unmute_gateway("Dauer-RX-Automatik")
            else:
                free_ok=(not self.rx_was_active and self.rx_last_db <= self.protect_free_threshold.value())
                if free_ok:
                    if self.protection_rx_free_since is None:
                        self.protection_rx_free_since=now
                        self._set_big_rx_status(False)
                        if self.diagnostic_mode.isChecked():
                            self.log(f"Schutzfreigabe: RX-Frei-Timer gestartet ({self.rx_last_db:.1f} dBFS).")
                    if now-self.protection_rx_free_since >= self.protect_free_seconds.value():
                        self.log(f"Schutzfreigabe: Funk-RX {self.protect_free_seconds.value()} s stabil frei; Gateway wird wieder aktiviert.")
                        self.unmute_gateway("Dauer-RX-Automatik")
                else:
                    if self.protection_rx_free_since is not None and self.diagnostic_mode.isChecked():
                        self.log("Schutzfreigabe: Frei-Timer zurückgesetzt – RX wieder aktiv oder Pegel zu hoch.")
                    self.protection_rx_free_since=None
                    self._set_big_rx_status(bool(self.rx_was_active))
        # Repeat room announcement for automatically entered TeamSpeak/Mumble rooms.
        if (self.protection_muted and self.protection_reason == "Dauer-RX"
                and (self.protection_auto_move_active or self.protection_mumble_auto_move_active)
                and self.protect_room_repeat.isChecked()
                and self.protection_last_room_announcement
                and now-self.protection_last_room_announcement >= self.protect_room_repeat_min.value()*60):
            self.play_protection_announcement(self.protect_room_wav.text(),"Gateway im Störungsraum")
            self.protection_last_room_announcement=now

        # TeamSpeak-Störungsraum.  Poll slowly so ClientQuery is not flooded.
        if self.protect_room_enabled.isChecked() and self.ts_enabled.isChecked() and now-self.protection_last_ts_check >= 2.0:
            self.protection_last_ts_check=now
            try:
                self._configure_teamspeak(); key,server_name=self.ts_client.server_identity(); room=self.protection_ts_rooms.get(key)
                cid,cname=self.ts_client.current_channel()
                in_room=bool(room and cid == int(room.get("cid",-1)))
                if in_room and not self.protection_auto_move_active:
                    if not self.protection_muted or self.protection_reason != "Störungsraum":
                        self.mute_gateway("Störungsraum",self.protect_room_wav.text())
                        self.protection_last_room_announcement=now
                    elif self.protect_room_repeat.isChecked() and now-self.protection_last_room_announcement >= self.protect_room_repeat_min.value()*60:
                        self.play_protection_announcement(self.protect_room_wav.text(),"Gateway im Störungsraum")
                        self.protection_last_room_announcement=now
                elif self.protection_muted and self.protection_reason == "Störungsraum":
                    self.unmute_gateway("Störungsraum verlassen")
            except Exception as e:
                if self.diagnostic_mode.isChecked(): self.log(f"Störungsraum-Prüfung nicht möglich: {e}")

    def show_copyable_error(self,title,text):
        """Show an error dialog whose complete text can be copied easily."""
        msg=QMessageBox(self)
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setWindowTitle(title)
        msg.setText(str(text))
        msg.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        copy_btn=msg.addButton("Fehler kopieren", QMessageBox.ButtonRole.ActionRole)
        msg.addButton(QMessageBox.StandardButton.Ok)
        msg.exec()
        if msg.clickedButton() is copy_btn:
            QApplication.clipboard().setText(str(text))

    def copy_teamspeak_status(self):
        text=self.ts_status.text()
        channel=self.ts_channel.text() if hasattr(self,"ts_channel") else ""
        speaker=self.ts_speaker.text()
        QApplication.clipboard().setText(f"{text}\n{channel}\n{speaker}")
        self.log("TeamSpeak-Status in die Zwischenablage kopiert.")

    def toggle_ts_api_key_visibility(self,visible):
        self.ts_api_key.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )

    def _configure_teamspeak(self):
        self.ts_client.configure(
            self.ts_host.text().strip() or "127.0.0.1",
            self.ts_port.value(),
            self.ts_api_key.text().strip(),
        )

    def load_ts_api_key(self):
        key=read_default_api_key()
        if key:
            self.ts_api_key.setText(key)
            self.save_cfg()
            self.ts_status.setText("TeamSpeak: API-Key aus clientquery.ini geladen")
        else:
            QMessageBox.warning(
                self,"TeamSpeak ClientQuery",
                "Kein ClientQuery API-Key in ~/.ts3client/clientquery.ini gefunden.\n"
                "Bitte ClientQuery im TeamSpeak-3-Client aktivieren oder den API-Key manuell eintragen."
            )

    def refresh_ts_channels(self):
        try:
            self._configure_teamspeak()
            current_cid, current_name=self.ts_client.current_channel()
            channels=self.ts_client.channels()
            self.ts_channel.setText(f"Aktiver TeamSpeak-Channel: {current_name} (CID {current_cid})")
            self.ts_channel_combo.clear()
            current_index=-1
            for cid,name in channels:
                self.ts_channel_combo.addItem(f"{name}  (CID {cid})", cid)
                if cid == current_cid:
                    current_index=self.ts_channel_combo.count()-1
            if current_index >= 0:
                self.ts_channel_combo.setCurrentIndex(current_index)
            if not channels:
                self.ts_channel_combo.addItem("Keine sichtbaren Channels gefunden", None)
            self.log(f"TeamSpeak Channel-Liste geladen: {len(channels)} Channel(s).")
        except Exception as e:
            self.log(f"TeamSpeak Channel-Liste konnte nicht geladen werden: {e}")
            self.show_copyable_error("TeamSpeak Channels", str(e))

    def move_ts_gateway(self):
        cid=self.ts_channel_combo.currentData()
        if cid is None:
            QMessageBox.information(self,"TeamSpeak Channel","Bitte zuerst die Channel-Liste laden und einen Ziel-Channel auswählen.")
            return
        try:
            self._configure_teamspeak()
            before_cid,before_name=self.ts_client.current_channel()
            if int(cid) == int(before_cid or 0):
                self.ts_channel.setText(f"Aktiver TeamSpeak-Channel: {before_name} (CID {before_cid})")
                QMessageBox.information(self,"TeamSpeak Channel","Das Gateway befindet sich bereits in diesem Channel.")
                return
            self.ts_client.move_self(int(cid))
            after_cid,after_name=self.ts_client.current_channel()
            self.ts_channel.setText(f"Aktiver TeamSpeak-Channel: {after_name} (CID {after_cid})")
            self.log(f"TeamSpeak Gateway verschoben: {before_name} (CID {before_cid}) -> {after_name} (CID {after_cid}).")
            QMessageBox.information(self,"TeamSpeak Channel",f"Gateway wurde nach '{after_name}' verschoben.")
            self.refresh_ts_channels()
        except Exception as e:
            self.log(f"TeamSpeak Gateway konnte nicht verschoben werden: {e}")
            self.show_copyable_error("TeamSpeak Channel verschieben", str(e))

    def test_teamspeak(self):
        try:
            self._configure_teamspeak()
            info=self.ts_client.test()
            cid,cname=self.ts_client.current_channel()
            self.ts_status.setText(f"TeamSpeak: ClientQuery verbunden ({info})")
            if hasattr(self,"pc_ts_status"):
                self.pc_ts_status.setText(f"TeamSpeak: ClientQuery verbunden ({info}), Channel: {cname}")
            self.ts_channel.setText(f"Aktiver TeamSpeak-Channel: {cname} (CID {cid})")
            self.log(f"TeamSpeak ClientQuery: Verbindungstest erfolgreich ({info}, Channel={cname}).")
            self.refresh_ts_channels()
        except Exception as e:
            self.ts_status.setText(f"TeamSpeak: nicht verbunden ({e})")
            if hasattr(self,"pc_ts_status"):
                self.pc_ts_status.setText(f"TeamSpeak: nicht verbunden ({e})")
            self.log(f"TeamSpeak ClientQuery: Verbindungstest fehlgeschlagen: {e}")
            self.show_copyable_error("TeamSpeak ClientQuery", str(e))

    def poll_integrations(self):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if hasattr(self,"mumble_enabled"):
            now=time.monotonic()
            if now-self.mumble_last_poll >= 1.5:
                self.mumble_last_poll=now
                if self.mumble_enabled.isChecked():
                    try:
                        status=self.mumble_local.status(); self._apply_mumble_status(status)
                        marker=self._mumble_local_status_text(status)
                        if marker != self.mumble_last_status:
                            self.log("Mumble: " + marker); self.mumble_last_status=marker
                    except Exception as e:
                        self.voip_speaker_cache["mumble_external"] = (
                            None, time.monotonic()
                        )
                        marker=f"Mumble Status unklar – lokale Steuerung nicht lesbar ({e})"
                        self.mumble_status.setText(marker)
                        if marker != self.mumble_last_status:
                            self.log("Mumble: " + marker)
                            self.mumble_last_status=marker
                else:
                    self.voip_speaker_cache["mumble_external"] = (
                        None, time.monotonic()
                    )
                    self.mumble_status.setText("Mumble-Modul ausgeschaltet")
                    self.mumble_channel.setText("Aktiver Mumble-Channel: —")
                    self.mumble_speaker.setText("Aktueller Mumble-Sprecher: —")
                    self.mumble_details.setText("Lokale Steuerung: —")
                    self.mumble_last_status=None

        if not hasattr(self,"ts_enabled"):
            return

        if not self.ts_enabled.isChecked():
            if self.ts_commander_state:
                try:
                    self._configure_teamspeak()
                    self.ts_client.set_channel_commander(False)
                except Exception:
                    pass
            self.ts_commander_state=False
            self.ts_commander_needs_sync=True
            self.ts_commander_wanted=False
            self.ts_client.close()
            self.ts_status.setText("TeamSpeak: Modul ausgeschaltet")
            self.ts_channel.setText("Aktiver TeamSpeak-Channel: —")
            self.ts_speaker.setText("Aktueller TeamSpeak-Sprecher: —")
            self.ts_last_status=None
            self.ts_last_speakers=None
            self.voip_speaker_cache["teamspeak"] = (
                None, time.monotonic()
            )
            self.ts_last_channel=None
            self.ts_self_talking=False
            return

        try:
            self._configure_teamspeak()
            # current_channel() ruft whoami() auf und setzt damit die eigene Client-ID.
            # Danach kann speakers() den eigenen Sprechstatus sicher erkennen.
            current_cid,current_name=self.ts_client.current_channel()
            speakers=self.ts_client.speakers()
            self.ts_status.setText("TeamSpeak: ClientQuery verbunden")
            self.ts_channel.setText(f"Aktiver TeamSpeak-Channel: {current_name} (CID {current_cid})")
            speaker_text=", ".join(speakers) if speakers else "—"
            self.ts_speaker.setText(f"Aktueller TeamSpeak-Sprecher: {speaker_text}")

            if getattr(self,"parrot_commander_hold",False):
                # During a papagei return, playback state is authoritative.
                # Do not let TeamSpeak VOX/self_talking or Funk-RX polling
                # briefly clear Channel Commander in quiet audio passages.
                wanted=True
                self.ts_commander_wanted=True
                if self.ts_commander_needs_sync or not self.ts_commander_state:
                    self.ts_client.set_channel_commander(True)
                    self.ts_commander_state=True
                    self.ts_commander_needs_sync=False
                    self.log(
                        "TeamSpeak Channel Commander: EIN "
                        f"({self.parrot_commander_hold_source or 'Papagei'} – Wiedergabe-Haltefunktion)"
                    )
            elif self._is_pc_mode():
                auto=bool(self.pc_ts_commander_manual.isChecked())
                talking=bool(self.ts_client.self_talking())
                self.ts_self_talking=talking
                wanted=bool(auto and talking)
                self.ts_commander_wanted=wanted
                if self.ts_commander_needs_sync or self.ts_commander_state != wanted:
                    self.ts_client.set_channel_commander(wanted)
                    self.ts_commander_state=wanted
                    self.ts_commander_needs_sync=False
                    self.log(
                        "TeamSpeak Channel Commander: " +
                        ("EIN (eigener PC-User spricht)" if wanted else "AUS")
                    )
                if hasattr(self,"pc_ts_status"):
                    if not auto:
                        detail="Automatik AUS"
                    elif talking:
                        detail="du sprichst – Channel Commander EIN"
                    else:
                        detail="du sprichst nicht – Channel Commander AUS"
                    self.pc_ts_status.setText("TeamSpeak verbunden – " + detail)
            elif self.ts_commander_enabled.isChecked():
                if self.ts_commander_needs_sync or self.ts_commander_state != self.ts_commander_wanted:
                    self.ts_client.set_channel_commander(self.ts_commander_wanted)
                    self.ts_commander_state=self.ts_commander_wanted
                    self.ts_commander_needs_sync=False
                    self.log(
                        "TeamSpeak Channel Commander: " +
                        ("EIN (Funk-RX)" if self.ts_commander_state else "AUS")
                    )
            elif self.ts_commander_state:
                self.ts_client.set_channel_commander(False)
                self.ts_commander_state=False
                self.ts_commander_needs_sync=False

            status="connected"
            speakers_tuple=tuple(speakers)
            if self.ts_last_status != status:
                self.log("TeamSpeak-Modul verbunden.")
            channel_state=(current_cid,current_name)
            if self.ts_last_channel != channel_state:
                self.log(f"TeamSpeak aktiver Channel: {current_name} (CID {current_cid}).")
            if self.ts_last_speakers != speakers_tuple and speakers:
                self.log("TeamSpeak spricht: " + ", ".join(speakers))
            self.ts_last_status=status
            self.ts_last_speakers=speakers_tuple
            self.voip_speaker_cache["teamspeak"] = (
                self.ts_client.remote_speakers(),
                time.monotonic()
            )
            self.ts_last_channel=channel_state
        except Exception as e:
            msg=str(e)
            self.ts_status.setText(f"TeamSpeak: nicht verbunden ({msg})")
            if hasattr(self,"pc_ts_status") and self._is_pc_mode():
                self.pc_ts_status.setText(f"TeamSpeak: nicht verbunden ({msg})")
            self.ts_channel.setText("Aktiver TeamSpeak-Channel: —")
            self.ts_speaker.setText("Aktueller TeamSpeak-Sprecher: —")
            if self.ts_last_status != msg:
                self.log(f"TeamSpeak-Modul nicht verfügbar: {msg}")
            self.ts_last_status=msg
            self.ts_last_speakers=None
            self.voip_speaker_cache["teamspeak"] = (
                None, time.monotonic()
            )
            self.ts_last_channel=None
            self.ts_self_talking=False
            self.ts_commander_state=False
            self.ts_commander_needs_sync=True

    def _mumble_local_status_text(self, status):
        if not status.get("installed"):
            return "Mumble nicht installiert"
        if not status.get("running"):
            return "Mumble installiert – Client nicht gestartet"
        if status.get("connected") is None:
            return "Mumble Status unklar – Verbindungsstatus nicht lesbar"
        if not status.get("connected"):
            return "Mumble läuft – nicht mit Server verbunden"
        if status.get("detail_errors"):
            return "Mumble verbunden – Zusatzstatus teilweise nicht lesbar"
        return "Mumble verbunden"

    def test_mumble_local(self):
        try:
            status=self.mumble_local.status()
            self._apply_mumble_status(status)
            self.log("Mumble lokale Prüfung: " + self._mumble_local_status_text(status))
        except Exception as e:
            self.mumble_status.setText(f"Mumble läuft – lokale Steuerung konnte nicht gelesen werden ({e})")
            self.show_copyable_error("Mumble prüfen",str(e))

    def _apply_mumble_status(self,status):
        # Cache only reliable remote speaker information.
        speaker_errors = any(
            str(error).startswith(("speakers:", "deaf:"))
            for error in (status.get("detail_errors") or [])
        )

        names = None

        if (
            self.mumble_enabled.isChecked()
            and status.get("connected") is True
            and status.get("deaf") is False
            and not speaker_errors
            and isinstance(status.get("speakers"), (list, tuple))
            and isinstance(status.get("user"), str)
            and status["user"].strip()
        ):
            own_name = status["user"].strip().casefold()

            names = tuple(
                name.strip()
                for name in status["speakers"]
                if isinstance(name, str)
                and name.strip()
                and name.strip().casefold() != own_name
            )

            if any(
                not isinstance(name, str)
                for name in status["speakers"]
            ):
                names = None

        stamp = time.monotonic()

        self.voip_speaker_cache["mumble_external"] = (
            names, stamp
        )

        self._mumble_roger_context = (
            (own_name, stamp)
            if names is not None else (None, 0.0)
        )

        self.mumble_status.setText(self._mumble_local_status_text(status))
        if not status.get("connected"):
            self.mumble_channel.setText("Aktiver Mumble-Channel: —")
            self.mumble_speaker.setText("Aktueller Mumble-Sprecher: —")
            self.mumble_details.setText("Lokale Steuerung: " + ("verfügbar" if status.get("running") else "—"))
            return
        channel=status.get("channel") or "—"
        server=status.get("server") or "—"
        port=status.get("port") or 64738
        user=status.get("user") or "—"
        speakers=status.get("speakers") or []
        self.mumble_channel.setText(f"Aktiver Mumble-Channel: {channel}")
        self.mumble_speaker.setText("Aktueller Mumble-Sprecher: " + (", ".join(speakers) if speakers else "—"))
        muted=status.get("muted")
        deaf=status.get("deaf")
        txmode=status.get("transmit_mode")
        details=(
            f"Server: {server}:{port} | Benutzer: {user} | "
            f"Mute: {'—' if muted is None else 'ja' if muted else 'nein'} | "
            f"Deaf: {'—' if deaf is None else 'ja' if deaf else 'nein'} | "
            f"Transmit-Mode: {'—' if txmode is None else txmode}"
        )
        if status.get("detail_errors"):
            details += " | Teilstatus: " + "; ".join(status.get("detail_errors") or [])
        self.mumble_details.setText(details)
        if not self.mumble_gateway_name.text().strip() and status.get("user"):
            self.mumble_gateway_name.setText(status["user"])

    def install_mumble_components(self):
        packages=[]
        if not shutil.which("mumble"):
            packages.append("mumble")

        # Check Ice both in the FunkGateway interpreter and in Ubuntu's system
        # interpreter. Older FunkGateway venvs may not expose distro packages.
        ice_here=self.mumble_ice.ice_python_available()
        ice_system=False
        ice_system_version=""
        if not ice_here:
            try:
                r=subprocess.run(
                    ["/usr/bin/python3","-c","import Ice; print(Ice.stringVersion())"],
                    text=True,capture_output=True,timeout=5
                )
                ice_system=(r.returncode==0)
                ice_system_version=(r.stdout or "").strip()
            except Exception:
                pass
        if not ice_here and not ice_system:
            packages.append("python3-zeroc-ice")

        if not Path("/usr/share/ice/slice").exists():
            packages.append("zeroc-ice-slice")
        if not shutil.which("ssh"):
            packages.append("openssh-client")

        if not packages:
            if ice_here:
                ver=self.mumble_ice.ice_version() or "unbekannt"
                QMessageBox.information(
                    self,"Mumble",
                    f"Alle benötigten Mumble-/Ice-Komponenten sind installiert.\n"
                    f"Python-Ice: OK ({ver})"
                )
            elif ice_system:
                answer=QMessageBox.question(
                    self,"Mumble / Python-Ice",
                    "System-Python: Ice vorhanden"
                    + (f" ({ice_system_version})" if ice_system_version else "")
                    + "\nFunkGateway-venv: Ice nicht nutzbar\n\n"
                      "Soll FunkGateway die virtuelle Python-Umgebung jetzt automatisch "
                      "sichern und mit --system-site-packages neu erstellen?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes
                )
                if answer == QMessageBox.StandardButton.Yes:
                    try:
                        self.repair_funkgateway_venv_for_ice()
                    except Exception as e:
                        self.show_copyable_error("FunkGateway-venv reparieren",str(e))
            return

        cmd=["pkexec","apt-get","install","-y",*packages]
        try:
            self.log("Mumble-Komponenten werden installiert: " + ", ".join(packages))
            result=subprocess.run(cmd,text=True,capture_output=True)
            if result.returncode != 0:
                raise RuntimeError((result.stderr or result.stdout or "Installation fehlgeschlagen").strip())
            QMessageBox.information(
                self,"Mumble",
                "Installation abgeschlossen: " + ", ".join(packages)
                + "\n\nBitte FunkGateway jetzt einmal vollständig beenden und neu starten, "
                  "damit neu installierte Python-Systemmodule sicher erkannt werden."
            )
            self.log("Mumble-Komponenten installiert. Neustart von FunkGateway empfohlen.")
        except Exception as e:
            manual="sudo apt install " + " ".join(packages)
            self.show_copyable_error(
                "Mumble-Komponenten installieren",
                f"{e}\n\nAlternativ im Terminal:\n{manual}"
            )

    def test_mumble_bridge(self):
        try:
            url=self.mumble_bridge_url.text().strip()
            token=self.mumble_bridge_token.text().strip()
            st=self.mumble_bridge.status(url)
            gw=self.mumble_bridge.gateway(url,token)
            g=gw.get("gateway",{})
            txt=(f"Bridge verbunden – Version {st.get('bridge_version','?')}; "
                 f"Token gültig; Gateway {g.get('name','?')}; "
                 f"Channel {g.get('channel_name') or g.get('channel','?')}")
            self.mumble_bridge_status.setText(txt)
            self.log("Mumble Bridge: Verbindung und Token erfolgreich geprüft.")
        except Exception as e:
            self.mumble_bridge_status.setText(f"Bridge: nicht bereit ({e})")
            self.show_copyable_error("Mumble Bridge",str(e))

    def save_mumble_admin_package(self):
        try:
            root=Path(__file__).resolve().parents[1]
            src=root / "admin" / "FunkGateway-Mumble-Admin-Paket-0.1.1.zip"
            if not src.exists():
                raise RuntimeError("Das mitgelieferte Admin-Paket wurde nicht gefunden.")
            target,_=QFileDialog.getSaveFileName(self,"Admin-Paket speichern",str(Path.home()/src.name),"ZIP-Datei (*.zip)")
            if not target: return
            shutil.copy2(src,target)
            self.log(f"Mumble Admin-Paket gespeichert: {target}")
            QMessageBox.information(self,"Mumble Admin-Paket","Admin-Paket gespeichert. Gib diese ZIP-Datei an deinen Mumble-Server-Admin weiter. Er richtet Ice/Bridge ein und gibt dir anschließend nur Bridge-Adresse + persönliches Token.")
        except Exception as e:
            self.show_copyable_error("Admin-Paket speichern",str(e))

    def toggle_mumble_secrets(self, shown):
        mode=QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        self.mumble_read_secret.setEchoMode(mode)
        self.mumble_write_secret.setEchoMode(mode)

    def show_mumble_ssh_help(self):
        text=(
            "SSH sicher für FunkGateway einrichten\n\n"
            "Empfohlen: SSH-Key statt gespeichertem Passwort. FunkGateway startet den Tunnel im "
            "Batch-Modus und speichert absichtlich kein SSH-Passwort.\n\n"
            "1. Auf dem Funkrechner einen Schlüssel erzeugen:\n"
            "   ssh-keygen -t ed25519\n\n"
            "2. Öffentlichen Schlüssel auf den Server kopieren:\n"
            "   ssh-copy-id -p <PORT> <BENUTZER>@<SERVER>\n\n"
            "3. Verbindung testen:\n"
            "   ssh -p <PORT> <BENUTZER>@<SERVER>\n\n"
            "4. Bei einem Schlüssel mit Passphrase: ssh-agent verwenden und den Schlüssel einmal "
            "entsperren (z. B. ssh-add ~/.ssh/id_ed25519).\n\n"
            "Danach in FunkGateway nur SSH-Server, Port und Benutzer eintragen.\n\n"
            "Nicht empfohlen: Root-Login, Passwort im Skript oder Passwort in Konfigurationsdateien."
        )
        QMessageBox.information(self,"SSH sicher einrichten",text)

    def choose_mumble_slice(self):
        p,_=QFileDialog.getOpenFileName(self,"Passende Murmur.ice auswählen","","Murmur.ice (*.ice);;Alle Dateien (*)")
        if p:
            self.mumble_slice.setText(p); self.save_cfg()

    def _mumble_ice_endpoint(self):
        mode=self.mumble_ice_mode.currentData()
        if mode == "bridge":
            raise RuntimeError("Bridge-Modus verwendet kein direktes Ice. Bitte 'Bridge-Verbindung / Token prüfen' verwenden.")
        if mode == "off":
            raise RuntimeError("Erweiterte Serversteuerung ist ausgeschaltet.")
        if mode == "ssh":
            return "127.0.0.1", self.mumble_ice_port.value()
        return self.mumble_ice_host.text().strip() or "127.0.0.1", self.mumble_ice_port.value()

    def start_mumble_ssh_tunnel(self):
        if self.mumble_ice_mode.currentData() != "ssh":
            QMessageBox.information(self,"Mumble Ice","Bitte als Anbindung zuerst 'Ice über SSH-Tunnel' auswählen.")
            return
        try:
            msg=self.mumble_ice.start_ssh_tunnel(
                self.mumble_ssh_host.text().strip(),self.mumble_ssh_port.value(),
                self.mumble_ssh_user.text().strip(),self.mumble_ice_port.value())
            self.mumble_ice_status.setText("Erweiterte Serversteuerung: " + msg)
            self.log("Mumble Ice: " + msg)
        except Exception as e:
            self.mumble_ice_status.setText(f"Erweiterte Serversteuerung: SSH-Tunnel fehlgeschlagen ({e})")
            self.show_copyable_error("Mumble SSH-Tunnel",str(e))

    def stop_mumble_ssh_tunnel(self):
        try:
            had_proc=bool(self.mumble_ice.tunnel_proc)
            self.mumble_ice.stop_tunnel()
            if had_proc:
                msg="Von FunkGateway gestarteter SSH-Tunnel wurde gestoppt."
            else:
                msg=(
                    "FunkGateway hatte keinen eigenen SSH-Tunnel-Prozess zum Stoppen. "
                    "Ein extern gestarteter SSH-Tunnel wird aus Sicherheitsgründen nicht beendet."
                )
            self.mumble_ice_status.setText("Erweiterte Serversteuerung: " + msg)
            self.log("Mumble Ice: " + msg)
        except Exception as e:
            self.show_copyable_error("Mumble SSH-Tunnel stoppen",str(e))

    def _parse_ice_endpoints(self, text):
        found=[]
        seen=set()
        for line in str(text).splitlines():
            low=line.lower()
            if "ice=" in low or "murmurice" in low:
                pm=re.search(r"(?:^|\\s)-p\\s+(\\d{1,5})(?:\\s|$|\\\")",line)
                ph=re.search(r"(?:^|\\s)-h\\s+([^\\s\\\"]+)",line)
                if pm:
                    port=int(pm.group(1))
                    if 1 <= port <= 65535:
                        host=ph.group(1) if ph else "127.0.0.1"
                        key=(host,port)
                        if key not in seen:
                            seen.add(key); found.append((host,port,line.strip()))
        return found

    def detect_mumble_ice_settings(self):
        mode=self.mumble_ice_mode.currentData()
        try:
            outputs=[]
            if mode == "ssh":
                host=self.mumble_ssh_host.text().strip()
                user=self.mumble_ssh_user.text().strip()
                port=self.mumble_ssh_port.value()
                if not host:
                    raise RuntimeError("Bitte zuerst den SSH-Server eintragen.")
                target=f"{user}@{host}" if user else host
                remote_cmd="""for f in \
\"$HOME/MumbleFunk/murmur.ini\" \
\"$HOME/murmur.ini\" \
\"/etc/mumble-server.ini\" \
\"/etc/mumble-server/mumble-server.ini\" \
\"/etc/murmur.ini\"; do
  if [ -r \"$f\" ]; then
    echo \"### $f\"
    grep -Ei '^[[:space:]]*ice[[:space:]]*=' \"$f\" 2>/dev/null || true
  fi
done"""
                cmd=["ssh","-p",str(port),"-o","BatchMode=yes","-o","ConnectTimeout=7",target,remote_cmd]
                r=subprocess.run(cmd,text=True,capture_output=True,timeout=12)
                if r.returncode != 0:
                    raise RuntimeError((r.stderr or r.stdout or "SSH-Erkennung fehlgeschlagen. SSH-Key/Agent prüfen.").strip())
                outputs.append(r.stdout)
            else:
                candidates=[
                    Path.home()/"MumbleFunk/murmur.ini",
                    Path.home()/"murmur.ini",
                    Path("/etc/mumble-server.ini"),
                    Path("/etc/mumble-server/mumble-server.ini"),
                    Path("/etc/murmur.ini"),
                ]
                for p in candidates:
                    if p.exists() and os.access(p,os.R_OK):
                        outputs.append(f"### {p}\\n"+p.read_text(errors="ignore"))
            found=self._parse_ice_endpoints("\\n".join(outputs))
            ports=sorted(set(int(x[1]) for x in found))
            if not ports:
                raise RuntimeError("Kein Ice-Port automatisch gefunden. Bitte Port manuell eintragen oder dem SSH-Benutzer Leserechte auf die Murmur-Konfiguration geben.")
            if len(ports) > 1:
                raise RuntimeError("Mehrere mögliche Ice-Ports gefunden: "+", ".join(map(str,ports))+". Bitte den passenden Port manuell auswählen.")
            ice_port=ports[0]
            self.mumble_ice_port.setValue(ice_port)
            if mode == "ssh":
                self.mumble_ice_host.setText("127.0.0.1")
                msg=f"Ice automatisch erkannt: Server-Port {ice_port}. Für den SSH-Tunnel wird lokal ebenfalls Port {ice_port} verwendet."
            else:
                msg=f"Ice automatisch erkannt: Port {ice_port}."
            self.mumble_ice_status.setText("Erweiterte Serversteuerung: "+msg)
            self.log("Mumble Ice: "+msg)
            self.save_cfg()
        except Exception as e:
            self.show_copyable_error("Ice-Einstellungen automatisch erkennen",str(e))

    def _funkgateway_venv_ice_state(self):
        root=Path(__file__).resolve().parent.parent
        vpy=root/".venv/bin/python"
        result={"venv":vpy.exists(),"system_ok":False,"system_version":"","venv_ok":False,"venv_error":""}
        try:
            r=subprocess.run(["/usr/bin/python3","-c","import Ice; print(Ice.stringVersion())"],text=True,capture_output=True,timeout=5)
            result["system_ok"]=(r.returncode==0)
            result["system_version"]=(r.stdout or "").strip()
        except Exception as e:
            result["system_error"]=str(e)
        if vpy.exists():
            try:
                r=subprocess.run([str(vpy),"-c","import Ice; print(Ice.stringVersion())"],text=True,capture_output=True,timeout=8)
                result["venv_ok"]=(r.returncode==0)
                if not result["venv_ok"]:
                    result["venv_error"]=(r.stderr or r.stdout or "").strip()
            except Exception as e:
                result["venv_error"]=str(e)
        return result

    def repair_funkgateway_venv_for_ice(self):
        """Start venv repair without blocking the Qt event loop."""
        root=Path(__file__).resolve().parent.parent
        script=root/"repair-venv.sh"
        if not script.exists():
            raise RuntimeError("repair-venv.sh fehlt im FunkGateway-Paket.")
        state=self._funkgateway_venv_ice_state()
        if not state.get("system_ok"):
            raise RuntimeError(
                "System-Python kann Ice ebenfalls nicht laden. "
                "Bitte zuerst auf 'Mumble-Komponenten installieren / reparieren' klicken."
            )
        if state.get("venv_ok"):
            QMessageBox.information(
                self,"Mumble / Python-Ice",
                "FunkGateway kann Python-Ice bereits laden. Eine Reparatur ist nicht nötig."
            )
            return
        if self.venv_repair_process and self.venv_repair_process.poll() is None:
            QMessageBox.information(
                self,"Mumble / Python-Ice",
                "Die Reparatur läuft bereits. Bitte warten, bis FunkGateway den Abschluss meldet."
            )
            return

        ensure_cfg()
        self.venv_repair_log_path=CFG_DIR/"venv-repair.log"
        self.venv_repair_log_handle=open(self.venv_repair_log_path,"w",encoding="utf-8")
        self.venv_repair_process=subprocess.Popen(
            [str(script)],
            cwd=str(root),
            stdout=self.venv_repair_log_handle,
            stderr=subprocess.STDOUT,
            text=True
        )
        self.venv_repair_message=QMessageBox(self)
        self.venv_repair_message.setWindowTitle("Mumble / Python-Ice")
        self.venv_repair_message.setIcon(QMessageBox.Icon.Information)
        self.venv_repair_message.setText(
            "FunkGateway repariert die Python-Umgebung im Hintergrund.\n\n"
            "Die Oberfläche bleibt dabei benutzbar. Bitte FunkGateway während "
            "der Reparatur nicht beenden."
        )
        self.venv_repair_message.setInformativeText(
            "Alte Umgebung wird gesichert, neue Umgebung wird erstellt und Python-Ice geprüft."
        )
        self.venv_repair_message.setStandardButtons(QMessageBox.StandardButton.NoButton)
        self.venv_repair_message.setModal(False)
        self.venv_repair_message.show()
        self.log("Python-Ice/venv-Reparatur im Hintergrund gestartet.")
        QTimer.singleShot(300,self._poll_venv_repair)

    def _poll_venv_repair(self):
        proc=self.venv_repair_process
        if not proc:
            return
        rc=proc.poll()
        if rc is None:
            QTimer.singleShot(300,self._poll_venv_repair)
            return

        try:
            if self.venv_repair_log_handle:
                self.venv_repair_log_handle.flush()
                self.venv_repair_log_handle.close()
        except Exception:
            pass
        self.venv_repair_log_handle=None

        try:
            log_text=self.venv_repair_log_path.read_text(encoding="utf-8",errors="replace")
        except Exception:
            log_text=""
        self.venv_repair_process=None

        if self.venv_repair_message:
            self.venv_repair_message.close()
            self.venv_repair_message=None

        if rc == 0:
            self.log("Python-Ice/venv-Reparatur erfolgreich abgeschlossen.")
            QMessageBox.information(
                self,"Mumble / Python-Ice",
                "Reparatur erfolgreich.\n\n"
                "Bitte FunkGateway jetzt vollständig beenden und neu starten. "
                "Danach sollte Python-Ice ohne weitere Schritte funktionieren."
            )
        else:
            tail="\n".join(log_text.splitlines()[-25:])
            self.log(f"Python-Ice/venv-Reparatur fehlgeschlagen (Exit {rc}).")
            self.show_copyable_error(
                "FunkGateway-venv reparieren",
                f"Die Reparatur ist mit Exit-Code {rc} fehlgeschlagen.\n\n"
                f"Protokoll: {self.venv_repair_log_path}\n\n{tail}"
            )

    def test_mumble_ice(self):
        try:
            if self.mumble_ice_mode.currentData()=="ssh":
                self.start_mumble_ssh_tunnel()
            host,port=self._mumble_ice_endpoint()
            read=self.mumble_read_secret.text()
            if not read: raise RuntimeError("Bitte das Ice Read-Secret eingeben. Es wird nicht gespeichert.")
            info=self.mumble_ice.test(host,port,self.mumble_slice.text(),read,self.mumble_ice_server_id.value())
            self.mumble_ice_status.setText(
                f"Ice verbunden – Server-ID {info['server_id']}, läuft: {info['running']}, "
                f"Channels: {info['channels']}, Benutzer: {info['users']}"
            )
            self.log("Mumble Ice: Verbindungstest erfolgreich.")
        except Exception as e:
            self.mumble_ice_status.setText(f"Erweiterte Serversteuerung: nicht verbunden ({e})")
            self.show_copyable_error("Mumble Ice",str(e))

    def refresh_mumble_ice_channels(self):
        if self.mumble_ice_mode.currentData() == "bridge":
            QMessageBox.information(self,"Mumble Bridge","Im Bridge-Modus legt der Server-Admin Normal- und Störungsraum fest. Der normale Gatewaybetreiber kann keine beliebigen Channels auswählen.")
            return
        try:
            host,port=self._mumble_ice_endpoint(); read=self.mumble_read_secret.text()
            if not read: raise RuntimeError("Bitte das Ice Read-Secret eingeben.")
            channels=self.mumble_ice.channels(host,port,self.mumble_slice.text(),read,self.mumble_ice_server_id.value())
            self.mumble_channels=channels
            if hasattr(self,"mumble_channel_list"):
                old_cid=self.mumble_channel_combo.currentData()
                self.mumble_channel_list.clear()
                selected_row=-1
                for cid,name,parent in channels:
                    self.mumble_channel_list.addItem(f"{name}  (CID {cid})")
                    item=self.mumble_channel_list.item(self.mumble_channel_list.count()-1)
                    item.setData(Qt.ItemDataRole.UserRole,cid)
                    item.setToolTip(f"CID {cid} | Parent {parent}")
                    if old_cid is not None and int(old_cid)==cid: selected_row=self.mumble_channel_list.count()-1
                if selected_row>=0: self.mumble_channel_list.setCurrentRow(selected_row)
                elif self.mumble_channel_list.count(): self.mumble_channel_list.setCurrentRow(0)
                self.mumble_room_count.setText(f"Raumliste: {len(channels)} Räume")
            for combo in (self.mumble_channel_combo,self.mumble_disturbance_combo):
                old=combo.currentData(); combo.clear(); idx=-1
                for cid,name,parent in channels:
                    combo.addItem(f"{name}  (CID {cid}, Parent {parent})",cid)
                    if old is not None and int(old)==cid: idx=combo.count()-1
                if idx>=0: combo.setCurrentIndex(idx)
                if not channels: combo.addItem("Keine Channels gefunden",None)
            room=self.mumble_disturbance_rooms.get(self._mumble_server_key())
            if room:
                i=self.mumble_disturbance_combo.findData(room.get("cid"))
                if i>=0: self.mumble_disturbance_combo.setCurrentIndex(i)
                self.mumble_disturbance_status.setText(f"Mumble-Störungsraum: {room.get('name','?')} (CID {room.get('cid','?')})")
            else:
                self.mumble_disturbance_status.setText("Mumble-Störungsraum: für diesen Server noch nicht eingerichtet")
            self.log(f"Mumble Ice: {len(channels)} Channels geladen.")
        except Exception as e:
            self.show_copyable_error("Mumble Channels",str(e))

    def _mumble_channel_list_selected(self):
        item=self.mumble_channel_list.currentItem() if hasattr(self,"mumble_channel_list") else None
        if item is None: return
        cid=item.data(Qt.ItemDataRole.UserRole)
        idx=self.mumble_channel_combo.findData(cid)
        if idx>=0: self.mumble_channel_combo.setCurrentIndex(idx)

    def _update_mumble_gateway_status(self,*_):
        if not hasattr(self,"mumble_gateway_status"): return
        name=self.mumble_gateway_name.text().strip() if hasattr(self,"mumble_gateway_name") else ""
        self.mumble_gateway_status.setText("Gateway-Benutzer: "+(name if name else "automatisch / noch nicht gesetzt"))

    def set_selected_mumble_gateway(self):
        item=self.mumble_user_list.currentItem() if hasattr(self,"mumble_user_list") else None
        if item is None:
            QMessageBox.information(self,"Mumble Gateway","Bitte zuerst links einen verbundenen Benutzer auswählen.")
            return
        data=item.data(Qt.ItemDataRole.UserRole) or {}
        name=str(data.get("name") or "").strip()
        if not name:
            QMessageBox.information(self,"Mumble Gateway","Der ausgewählte Benutzer hat keinen lesbaren Namen.")
            return
        self.mumble_gateway_name.setText(name)
        self.save_cfg()
        self._update_mumble_gateway_status()
        self.log(f"Mumble: Gateway-Benutzer gesetzt: {name}.")
        self.refresh_mumble_ice_users()

    def refresh_mumble_admin(self):
        self.refresh_mumble_ice_channels()
        self.refresh_mumble_ice_users()

    def refresh_mumble_ice_users(self):
        if self.mumble_ice_mode.currentData() == "bridge":
            QMessageBox.information(
                self,"Mumble Bridge",
                "Die freie Benutzerverwaltung ist im Bridge-Modus absichtlich nicht verfügbar."
            )
            return
        try:
            if self.mumble_ice_mode.currentData()=="ssh":
                self.start_mumble_ssh_tunnel()
            host,port=self._mumble_ice_endpoint()
            read=self.mumble_read_secret.text()
            if not read:
                raise RuntimeError("Bitte das Ice Read-Secret eingeben.")
            users=self.mumble_ice.users(
                host,port,self.mumble_slice.text(),read,self.mumble_ice_server_id.value()
            )
            self.mumble_user_list.clear()
            gateway_name=self.mumble_gateway_name.text().strip()
            for row in users:
                is_gateway=bool(gateway_name and row['name']==gateway_name)
                item_text=(
                    ("★ " if is_gateway else "")+
                    f"{row['name']}  |  {row['channel_name']} "
                    f"(CID {row['channel']}, Session {row['session']})"
                )
                self.mumble_user_list.addItem(item_text)
                item=self.mumble_user_list.item(self.mumble_user_list.count()-1)
                item.setData(Qt.ItemDataRole.UserRole,row)
                if is_gateway:
                    font=item.font(); font.setBold(True); item.setFont(font)
            self.mumble_user_status.setText(f"Benutzerliste: {len(users)} Benutzer verbunden")
            self._update_mumble_gateway_status()
            self.log(f"Mumble Ice: {len(users)} verbundene Benutzer geladen.")
        except Exception as e:
            self.mumble_user_status.setText(f"Benutzerliste: Fehler ({e})")
            self.show_copyable_error("Mumble Benutzerliste",str(e))

    def move_selected_mumble_user_manual(self):
        if self.mumble_ice_mode.currentData() == "bridge":
            QMessageBox.information(
                self,"Mumble Bridge",
                "Beliebige Benutzer dürfen im Bridge-Modus absichtlich nicht verschoben werden."
            )
            return
        item=self.mumble_user_list.currentItem()
        if item is None:
            QMessageBox.information(self,"Mumble Benutzer","Bitte zuerst einen verbundenen Benutzer auswählen.")
            return
        cid=self.mumble_channel_combo.currentData()
        if cid is None:
            QMessageBox.information(self,"Mumble Benutzer","Bitte zuerst einen Ziel-Channel auswählen.")
            return
        try:
            data=item.data(Qt.ItemDataRole.UserRole) or {}
            session=int(data.get("session"))
            name=str(data.get("name") or f"Session {session}")
            read=self.mumble_read_secret.text()
            write=self.mumble_write_secret.text()
            if not read:
                raise RuntimeError("Bitte das Ice Read-Secret eingeben.")
            if not write:
                raise RuntimeError("Bitte das Ice Write-Secret eingeben. Es wird nicht gespeichert.")
            if self.mumble_ice_mode.currentData()=="ssh":
                self.start_mumble_ssh_tunnel()
            host,port=self._mumble_ice_endpoint()
            result=self.mumble_ice.move_user(
                host,port,self.mumble_slice.text(),read,write,session,int(cid),
                self.mumble_ice_server_id.value()
            )
            self.log(
                f"Mumble Benutzer verschoben: {name} (Session {session}) "
                f"CID {result['old_channel']} -> CID {result['new_channel']}."
            )
            self.refresh_mumble_ice_users()
            QMessageBox.information(
                self,"Mumble Benutzer",
                f"{name} wurde von CID {result['old_channel']} nach CID {result['new_channel']} verschoben."
            )
        except Exception as e:
            self.show_copyable_error("Mumble Benutzer verschieben",str(e))

    def _mumble_gateway_name_value(self):
        name=self.mumble_gateway_name.text().strip()
        if not name:
            try: name=self.mumble_local.current_context().get("user","")
            except Exception: pass
        if not name: raise RuntimeError("Gateway-Mumble-Name konnte nicht bestimmt werden.")
        return name

    def _mumble_sink_inputs(self):
        """Find active Mumble playback sink-input IDs via PulseAudio/PipeWire."""
        ids=[]
        try:
            r=subprocess.run(["env","LC_ALL=C","pactl","list","sink-inputs"],text=True,capture_output=True,timeout=5)
            current=None
            is_mumble=False
            for raw in r.stdout.splitlines():
                line=raw.strip()
                m=re.match(r"Sink Input #(\\d+)",line)
                if m:
                    if current is not None and is_mumble:
                        ids.append(current)
                    current=int(m.group(1))
                    is_mumble=False
                    continue
                if current is not None and (
                    'application.name = "Mumble"' in line
                    or 'application.process.binary = "mumble"' in line
                    or 'application.id = "net.sourceforge.mumble.mumble"' in line
                ):
                    is_mumble=True
            if current is not None and is_mumble:
                ids.append(current)
        except Exception as e:
            self.log(f"Mumble-Audio: Wiedergabestream konnte nicht ermittelt werden: {e}")
        return sorted(set(ids))

    def _set_mumble_playback_muted(self, muted):
        """Mute only Mumble playback, never the entire radio/virtual sink."""
        if muted:
            ids=self._mumble_sink_inputs()
            self.mumble_muted_sink_inputs=ids
            for sid in ids:
                try:
                    self._invalidate_voip_roger_routes()
                    subprocess.run(
                        ["pactl","set-sink-input-mute",str(sid),"1"],
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3
                    )
                except Exception as e:
                    self.log(f"Mumble-Audio: Stream {sid} konnte nicht stummgeschaltet werden: {e}")
            if ids:
                self.log("Mumble-Audio für Raumwechsel vorübergehend stumm: "
                         + ", ".join(map(str,ids)))
            else:
                self.log("Mumble-Audio: kein aktiver Wiedergabestream zum Stummschalten gefunden.")
            return

        ids=list(self.mumble_muted_sink_inputs)
        self.mumble_muted_sink_inputs=[]
        for sid in ids:
            try:
                self._invalidate_voip_roger_routes()
                subprocess.run(
                    ["pactl","set-sink-input-mute",str(sid),"0"],
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3
                )
            except Exception as e:
                self.log(f"Mumble-Audio: Stream {sid} konnte nicht wieder freigegeben werden: {e}")
        if ids:
            self.log("Mumble-Audio nach Raumwechsel wieder freigegeben.")

    def _begin_mumble_room_change_guard(self, seconds=8.0):
        """Break local Mumble notification/feedback loops around a room change."""
        # If a previous guard is still active, first restore its remembered IDs.
        if self.mumble_muted_sink_inputs:
            self._set_mumble_playback_muted(False)
        self._set_mumble_playback_muted(True)
        self.mumble_room_guard_until=time.monotonic()+float(seconds)
        QTimer.singleShot(
            int(float(seconds)*1000),
            self._finish_mumble_room_change_guard
        )
        self.log(f"Mumble-Raumwechsel-Schutz für {float(seconds):.1f} s aktiv.")

    def _finish_mumble_room_change_guard(self):
        # Ignore an old timer when a newer guard is still active.
        if time.monotonic() < self.mumble_room_guard_until-0.15:
            return
        self._set_mumble_playback_muted(False)
        self.mumble_room_guard_until=0.0
        self.log("Mumble-Raumwechsel-Schutz beendet.")

    def move_mumble_gateway_manual(self):
        if self.mumble_ice_mode.currentData() == "bridge":
            QMessageBox.information(self,"Mumble Bridge","Im Bridge-Modus sind freie Channel-Wechsel absichtlich gesperrt. Die Bridge erlaubt nur die vom Admin freigegebenen Übergänge Normalraum ↔ Störungsraum.")
            return
        cid=self.mumble_channel_combo.currentData()
        if cid is None:
            QMessageBox.information(self,"Mumble Channel","Bitte zuerst die Channel-Liste laden und einen Ziel-Channel auswählen."); return
        try:
            write=self.mumble_write_secret.text(); read=self.mumble_read_secret.text()
            if not write: raise RuntimeError("Bitte das Ice Write-Secret eingeben. Es wird nicht gespeichert.")
            host,port=self._mumble_ice_endpoint(); name=self._mumble_gateway_name_value()
            self._begin_mumble_room_change_guard(8.0)
            old=self.mumble_ice.move_gateway(host,port,self.mumble_slice.text(),read,write,name,int(cid),self.mumble_ice_server_id.value())
            self.log(f"Mumble Gateway verschoben: CID {old} -> CID {cid} ({name}).")
            QMessageBox.information(self,"Mumble Channel",f"Gateway wurde von CID {old} nach CID {cid} verschoben.")
        except Exception as e:
            self.show_copyable_error("Mumble Channel verschieben",str(e))

    def _mumble_server_key(self):
        mode=self.mumble_ice_mode.currentData() or "off"
        endpoint=(self.mumble_ssh_host.text().strip() if mode == "ssh" else self.mumble_ice_host.text().strip()) or "127.0.0.1"
        return f"{mode}|{endpoint}|{self.mumble_ice_port.value()}|{self.mumble_ice_server_id.value()}"

    def set_mumble_disturbance_room(self):
        if self.mumble_ice_mode.currentData() == "bridge":
            QMessageBox.information(self,"Mumble Bridge","Im Bridge-Modus wird der Störungsraum vom Server-Admin beim Erzeugen deines Tokens festgelegt.")
            return
        cid=self.mumble_disturbance_combo.currentData()
        if cid is None:
            QMessageBox.information(self,"Mumble-Störungsraum","Bitte zuerst die Ice-Channel-Liste laden und einen Channel auswählen."); return
        name=self.mumble_disturbance_combo.currentText().split("  (CID",1)[0]
        key=self._mumble_server_key()
        self.mumble_disturbance_rooms[key]={"cid":int(cid),"name":name}
        self.mumble_disturbance_status.setText(f"Mumble-Störungsraum: {name} (CID {cid})")
        self.save_cfg(); self.log(f"Mumble-Störungsraum gespeichert: {name} (CID {cid}) für {key}.")

    def _auto_move_to_mumble_disturbance_room(self):
        if not self.protect_move_to_mumble_room.isChecked():
            return False
        mode=self.mumble_ice_mode.currentData()
        if mode == "off":
            self.log("Dauer-RX: Mumble-Störungsraum ist aktiviert, aber keine Mumble-Serveranbindung ausgewählt.")
            return False
        if mode == "bridge":
            try:
                token=self.mumble_bridge_token.text().strip()
                url=self.mumble_bridge_url.text().strip()
                self._begin_mumble_room_change_guard(8.0)
                result=self.mumble_bridge.disturbance(url,token)
                self.protection_mumble_auto_move_active=True
                self.log(
                    f"Dauer-RX: Mumble-Bridge hat Gateway sofort in den freigegebenen "
                    f"Störungsraum geschaltet (Channel {result.get('channel','?')}); "
                    f"RX-Frei ist dafür nicht erforderlich."
                )
                return True
            except Exception as e:
                self.log(f"Dauer-RX: Mumble-Bridge-Störungsraum konnte nicht aktiviert werden: {e}")
                return False
        room=self.mumble_disturbance_rooms.get(self._mumble_server_key())
        cid=room.get("cid") if room else None
        if cid is None:
            self.log("Dauer-RX: kein Mumble-Störungsraum für diesen Server definiert.")
            return False
        try:
            host,port=self._mumble_ice_endpoint()
            read=self.mumble_read_secret.text()
            write=self.mumble_write_secret.text()
            name=self._mumble_gateway_name_value()
            if not read or not write:
                raise RuntimeError("Ice Read-/Write-Secret ist für den automatischen Mumble-Störungsraum nicht in dieser Sitzung eingegeben.")
            state=self.mumble_ice.gateway_state(host,port,self.mumble_slice.text(),read,name,self.mumble_ice_server_id.value())
            self.protection_previous_mumble_channel=state["channel"]
            if int(state["channel"]) != int(cid):
                self._begin_mumble_room_change_guard(8.0)
                self.mumble_ice.move_gateway(host,port,self.mumble_slice.text(),read,write,name,int(cid),self.mumble_ice_server_id.value())
                self.log(f"Dauer-RX: Mumble-Gateway sofort in Störungsraum CID {cid} verschoben; offene Rauschsperre blockiert den Wechsel nicht.")
            else:
                self.log(f"Dauer-RX: Mumble-Gateway befindet sich bereits im Störungsraum CID {cid}.")
            self.protection_mumble_auto_move_active=True
            return True
        except Exception as e:
            self.log(f"Dauer-RX: Mumble-Störungsraum konnte nicht aktiviert werden: {e}")
            return False

    def _return_mumble_after_protection(self):
        if not self.protection_mumble_auto_move_active or not self.protect_return_mumble_channel.isChecked(): return
        if self.mumble_ice_mode.currentData() == "bridge":
            try:
                self._begin_mumble_room_change_guard(8.0)
                result=self.mumble_bridge.return_normal(self.mumble_bridge_url.text().strip(),self.mumble_bridge_token.text().strip())
                self.log(f"Mumble-Bridge: nach Schutz in den freigegebenen Normalraum zurückgekehrt (Channel {result.get('channel','?')}).")
            except Exception as e:
                self.log(f"Mumble-Bridge Rückkehr nach Schutz fehlgeschlagen: {e}")
            finally:
                self.protection_mumble_auto_move_active=False; self.protection_previous_mumble_channel=None
            return
        if self.protection_previous_mumble_channel is None: return
        try:
            host,port=self._mumble_ice_endpoint(); read=self.mumble_read_secret.text(); write=self.mumble_write_secret.text(); name=self._mumble_gateway_name_value()
            self._begin_mumble_room_change_guard(8.0)
            self.mumble_ice.move_gateway(host,port,self.mumble_slice.text(),read,write,name,int(self.protection_previous_mumble_channel),self.mumble_ice_server_id.value())
            self.log(f"Mumble: nach Schutz zurück in vorherigen Channel CID {self.protection_previous_mumble_channel} verschoben.")
        except Exception as e:
            self.log(f"Mumble Rückkehr nach Schutz fehlgeschlagen: {e}")
        finally:
            self.protection_mumble_auto_move_active=False; self.protection_previous_mumble_channel=None

    def build_log(self):
        w=QWidget(); v=QVBoxLayout(w)
        self.logbox=QTextEdit(); self.logbox.setReadOnly(True)

        controls=QHBoxLayout()
        self.verbose_log=QCheckBox("Ausführliches Log")
        self.verbose_log.setChecked(False)
        self.verbose_log.setToolTip(
            "Ohne Haken zeigt die Protokollansicht nur wichtige Betriebsereignisse "
            "wie PTT EIN/AUS, Sprecher, DTMF-Aktionen, Betriebsartwechsel, Schutz- "
            "und Fehlermeldungen. Mit Haken werden zusätzlich technische Detailmeldungen angezeigt. "
            "Die Logdatei auf der Festplatte bleibt unabhängig davon vollständig."
        )
        clear=QPushButton("Anzeige leeren"); clear.clicked.connect(self.logbox.clear)
        controls.addWidget(self.verbose_log)
        controls.addStretch(1)
        controls.addWidget(clear)

        hint=QLabel(
            "Kompaktmodus: wichtige Grundfunktionen. "
            "„Ausführliches Log“ zeigt zusätzlich Diagnose- und Ablaufdetails. "
            "Die gespeicherte Logdatei enthält weiterhin alle Meldungen."
        )
        hint.setWordWrap(True)

        v.addLayout(controls)
        v.addWidget(hint)
        v.addWidget(self.logbox)
        self.tabs.addTab(w,"Protokoll")

    def build_help(self):
        w=QWidget(); v=QVBoxLayout(w)
        search=QLineEdit(); search.setPlaceholderText("Hilfe durchsuchen – Suchwort eingeben und Enter drücken")
        h=QTextBrowser(); h.setOpenExternalLinks(True); h.setHtml(HELP_HTML)
        search.returnPressed.connect(lambda: h.find(search.text()))
        v.addWidget(search); v.addWidget(h); self.tabs.addTab(w,"Hilfe")

    @staticmethod
    def _is_compact_log_message(msg):
        """Return True for messages that belong in the normal compact log view."""
        m=str(msg)
        low=m.lower()

        # Always surface anything that looks like an error/problem.
        error_tokens=(
            "fehler","fehlgeschlagen","konnte nicht","nicht gefunden","warnung",
            "timeout","abgebrochen","blockiert","störung","not-aus","tot "
        )
        if any(token in low for token in error_tokens):
            return True

        # Core radio operation and user-visible state changes.
        prefixes=(
            "PTT EIN","PTT AUS",
            "TeamSpeak spricht:","Mumble spricht:",
            "DTMF-Code ","DTMF-Code vollständig:",
            "DTMF-AUTH","AUTH ",
            "Gateway gestartet","Gateway gestoppt",
            "FunkGateway ","Funk-RX aktiv:",
            "Papagei: RX begonnen","Papagei: Aufnahme beendet",
            "Papagei: Wiedergabe gestartet","Papagei: Wiedergabe beendet",
            "Papagei: bereit","Papagei-Isolation:",
            "Dauer-RX:","Selbstrücklauf-Schutz",
            "TeamSpeak aktiver Channel:","Mumble aktiver Channel:",
            "TeamSpeak Raum ","Mumble Raum ",
            "Rogerbeep ","Rufzeichenbake ","Papageibake ",
        )
        if any(m.startswith(prefix) for prefix in prefixes):
            return True

        # Important DTMF acknowledgement states, but not every retry/detail.
        if m.startswith("DTMF-Vollzugsmeldung"):
            important=(
                "PTT EIN","Wiedergabe gestartet","WAV beendet","beendet:",
                "Kanal frei","fehlgeschlagen"
            )
            return any(token in m for token in important)

        # Mode switches should always be visible.
        if ("Papagei EIN" in m or "VoIP-Betrieb" in m) and "DTMF" in m:
            return True

        return False

    def log(self,msg):
        ts=datetime.now().strftime("%H:%M:%S")

        # The on-screen view is compact by default.  The checkbox only controls
        # visibility; the persistent logfile below always receives every entry.
        verbose=bool(hasattr(self,"verbose_log") and self.verbose_log.isChecked())
        if verbose or self._is_compact_log_message(msg):
            self.logbox.append(f"[{ts}] {msg}")

        ensure_cfg()
        with open(LOG_FILE,"a",encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')} {msg}\n")


    def refresh_ports(self):
        """Serielle Schnittstellen neu suchen und den Status verständlich anzeigen."""
        wanted = getattr(self, "_wanted_port", None) or self.selected_port()
        self._wanted_port = None
        self.com_port.clear()

        for dev in discover_serial_ports():
            self.com_port.addItem(friendly_port_name(dev), dev)

        if wanted:
            i = self.com_port.findData(wanted)
            if i >= 0:
                self.com_port.setCurrentIndex(i)
            else:
                self.com_port.setEditText(wanted)

        visible_ports = [
            self.com_port.itemData(i) or self.com_port.itemText(i).split("  – " )[0].strip()
            for i in range(self.com_port.count())
        ]
        usb_ports = [
            port for port in visible_ports
            if str(port).startswith("/dev/ttyUSB") or str(port).startswith("/dev/ttyACM")
        ]

        if usb_ports:
            self.usb_serial_hint.setText(
                "USB-Seriell-Gerät erkannt: " + ", ".join(map(str, usb_ports))
            )
        else:
            self.usb_serial_hint.setText(
                "Kein USB-Seriell-Gerät gefunden. Das ist normal, wenn kein "
                "USB-Adapter angeschlossen ist. USB-Adapter erscheinen meist "
                "als /dev/ttyUSB0 oder /dev/ttyACM0. Danach einfach "
                "„Ports neu suchen“ drücken."
            )

        self.log(f"Serielle Ports neu gesucht: {self.com_port.count()} gefunden.")


    def selected_port(self):
        return self.com_port.currentData() or self.com_port.currentText().split("  – ")[0].strip()


    def ensure_gateway_sink(self):
        """Ensure the virtual FunkGateway_TX sink exists.

        FunkGateway_TX is the virtual playback target that applications such as
        TeamSpeak, Mumble or FRN should use.  PipeWire/Pulse creates it via
        module-null-sink.  The function is safe to call repeatedly.
        """
        if getattr(self, "_restore_transmission_blocked", False):
            return

        try:
            out = subprocess.check_output(
                ["pactl", "list", "short", "sinks"],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            if "funkgateway_tx" not in out:
                subprocess.run(
                    [
                        "pactl", "load-module", "module-null-sink",
                        "sink_name=funkgateway_tx",
                        "sink_properties=device.description=FunkGateway_TX",
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self.log("Virtueller Ausgang FunkGateway_TX wurde angelegt.")
            else:
                self.log("FunkGateway_TX ist vorhanden.")
            return True
        except Exception as e:
            self.log(f"FunkGateway_TX konnte nicht geprüft/angelegt werden: {e}")
            return False

    def _read_sink_inputs(self):
        """Return active Pulse/PipeWire playback streams in a simple structure."""
        try:
            out = subprocess.check_output(
                ["env","LC_ALL=C","pactl", "list", "sink-inputs"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=0.5,
            )
        except Exception:
            return []

        streams = []
        current = None
        for raw in out.splitlines():
            line = raw.strip()
            if line.startswith("Sink Input #"):
                if current:
                    streams.append(current)
                current = {
                    "id": line.split("#", 1)[1].strip(),
                    "sink": "",
                    "app": "",
                    "appid": "",
                    "binary": "",
                    "media": "",
                    "role": "",
                    "node": "",
                    "target": "",
                    "mute": False,
                    "mute_known": False,
                    "corked": None,
                }
            elif current is not None:
                if line.startswith("Sink:"):
                    current["sink"] = line.split(":", 1)[1].strip()
                elif 'application.name = ' in line:
                    current["app"] = line.split("=", 1)[1].strip().strip('"')
                elif line.startswith('application.id = '):
                    current["appid"] = line.split("=", 1)[1].strip().strip('"')
                elif 'application.process.binary = ' in line:
                    current["binary"] = line.split("=", 1)[1].strip().strip('"')
                elif line.startswith("Mute:"):
                    value = line.split(":", 1)[1].strip().lower()
                    current["mute"] = value == "yes"
                    current["mute_known"] = value in ("yes", "no")
                elif line.startswith("Corked:"):
                    value = line.split(":", 1)[1].strip().lower()
                    current["corked"] = (
                        value == "yes"
                        if value in ("yes", "no")
                        else None
                    )
                elif 'media.name = ' in line:
                    current["media"] = line.split("=", 1)[1].strip().strip('"')
                elif 'media.role = ' in line:
                    current["role"] = line.split("=", 1)[1].strip().strip('"')
                elif 'node.name = ' in line:
                    current["node"] = line.split("=", 1)[1].strip().strip('"')
                elif 'target.object = ' in line:
                    current["target"] = line.split("=", 1)[1].strip().strip('"')
        if current:
            streams.append(current)
        return streams

    def _funkgateway_sink_id(self):
        try:
            out = subprocess.check_output(
                ["pactl", "list", "short", "sinks"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=0.5,
            )
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "funkgateway_tx":
                    return parts[0]
        except Exception:
            pass
        return None

    def refresh_audio_streams(self):
        """Refresh running playback applications for easy GUI routing."""
        if not hasattr(self, "stream_combo"):
            return

        current_data = self.stream_combo.currentData()
        self.stream_combo.clear()
        streams = self._read_sink_inputs()

        for stream in streams:
            name = stream["app"] or stream["binary"] or stream["media"] or "Unbekannt"
            media = f" – {stream['media']}" if stream["media"] and stream["media"] != name else ""
            label = f"{name}{media}  (Stream {stream['id']})"
            self.stream_combo.addItem(label, stream["id"])

        if not streams:
            self.stream_combo.addItem("Keine laufenden Audioprogramme gefunden", None)
            self.stream_status.setText(
                "Starte z. B. TeamSpeak, Mumble oder FRN und lass dort kurz Audio laufen. "
                "Dann „Audioprogramme neu suchen“ drücken."
            )
            return

        # Restore previous selection if possible.
        if current_data is not None:
            for i in range(self.stream_combo.count()):
                if self.stream_combo.itemData(i) == current_data:
                    self.stream_combo.setCurrentIndex(i)
                    break

        self._update_stream_status()

    def _update_stream_status(self):
        if not hasattr(self, "stream_combo"):
            return
        sid = self.stream_combo.currentData()
        if sid is None:
            return
        sink_id = self._funkgateway_sink_id()
        for stream in self._read_sink_inputs():
            if stream["id"] == str(sid):
                if sink_id and stream["sink"] == sink_id:
                    self.stream_status.setText("OK: Dieses Programm läuft tatsächlich über FunkGateway_TX.")
                else:
                    self.stream_status.setText(
                        "ACHTUNG: Dieses Programm läuft derzeit NICHT über FunkGateway_TX. "
                        "Mit dem Routing-Knopf kann es umgeschaltet werden."
                    )
                return

    def route_stream_to_gateway(self, stream_id):
        """Move one active playback stream to FunkGateway_TX."""
        self._invalidate_voip_roger_routes()
        if not self.ensure_gateway_sink():
            return False
        try:
            subprocess.run(
                ["pactl", "move-sink-input", str(stream_id), "funkgateway_tx"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.log(f"Audiostream {stream_id} wurde zu FunkGateway_TX geroutet.")
            return True
        except Exception as e:
            self.log(f"Audiostream {stream_id} konnte nicht geroutet werden: {e}")
            return False

    def route_selected_stream(self):
        sid = self.stream_combo.currentData()
        if sid is None:
            QMessageBox.information(
                self, "Audio-Routing",
                "Es ist noch kein laufendes Audioprogramm ausgewählt."
            )
            return
        if self.route_stream_to_gateway(sid):
            self.refresh_audio_streams()

    def auto_route_known_apps(self):
        """Route common gateway applications automatically at gateway start.

        This intentionally targets only common radio/voice applications instead
        of blindly moving every desktop audio stream (e.g. Firefox or music).
        """
        self._invalidate_voip_roger_routes()
        known = (
            "teamspeak", "ts3client", "mumble", "frn", "free radio network",
            "zello", "discord"
        )
        sink_id = self._funkgateway_sink_id()
        moved = 0
        for stream in self._read_sink_inputs():
            haystack = " ".join(
                [stream["app"], stream["binary"], stream["media"]]
            ).lower()
            if any(token in haystack for token in known):
                if sink_id is None or stream["sink"] != sink_id:
                    if self.route_stream_to_gateway(stream["id"]):
                        moved += 1
        if moved:
            self.log(f"{moved} Audioprogramm(e) automatisch zu FunkGateway_TX geroutet.")
        self.refresh_audio_streams()

    @staticmethod
    def _is_known_voip_stream(stream):
        haystack=" ".join([
            stream.get("app",""),
            stream.get("binary",""),
            stream.get("media","")
        ]).lower()
        known=(
            "teamspeak","ts3client","mumble","frn","free radio network",
            "zello","discord"
        )
        return any(token in haystack for token in known)

    def _begin_rf_exclusive(self,label):
        """Start an exclusive internal RF announcement/bake protection window."""
        self.rf_exclusive_seq += 1
        token=self.rf_exclusive_seq
        self.rf_exclusive_tokens[token]=str(label)
        first=not self.rf_exclusive_active
        self.rf_exclusive_active=True
        self._sync_parrot_voip_playback_mute()
        if first:
            self.log(f"HF-Schutz aktiv: VoIP → Funk gesperrt ({label}).")
        return token

    def _end_rf_exclusive(self,token):
        label=self.rf_exclusive_tokens.pop(token,None)
        self.rf_exclusive_active=bool(self.rf_exclusive_tokens)
        self._sync_parrot_voip_playback_mute()
        if label is not None and not self.rf_exclusive_active:
            self.log(f"HF-Schutz beendet: VoIP → Funk wieder freigegeben ({label}).")

    def _sync_parrot_voip_playback_mute(self):
        """Physically mute VoIP playback streams while Papagei mode is active.

        Merely suppressing the PTT trigger is insufficient: while PTT is keyed
        for a Papagei replay/beacon/ACK, an unmuted TeamSpeak/Mumble stream on
        FunkGateway_TX would be mixed into the RF audio.  Therefore known VoIP
        sink-inputs themselves are muted during Papagei mode.
        """
        parrot_enabled=bool(
            hasattr(self,"parrot_enabled")
            and self.parrot_enabled.isChecked()
            and hasattr(self,"parrot_mute_voip")
            and self.parrot_mute_voip.isChecked()
        )
        enabled=bool(parrot_enabled or getattr(self,"rf_exclusive_active",False))

        if not enabled:
            if not self.parrot_muted_voip_streams:
                return
            current={str(x["id"]):x for x in self._read_sink_inputs()}
            for sid in list(self.parrot_muted_voip_streams):
                if sid not in current:
                    self.parrot_muted_voip_streams.discard(sid)
                    continue
                try:
                    self._invalidate_voip_roger_routes()
                    subprocess.run(
                        ["pactl","set-sink-input-mute",str(sid),"0"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                        check=True,
                    )
                    self.log(f"HF-Schutz: VoIP-Wiedergabestream {sid} wieder freigegeben.")
                except Exception as e:
                    self.log(f"HF-Schutz: VoIP-Wiedergabestream {sid} konnte nicht freigegeben werden: {e}")
                finally:
                    self.parrot_muted_voip_streams.discard(sid)
            return

        sink_id=self._funkgateway_sink_id()
        if enabled and not sink_id:
            # Ohne FunkGateway_TX existiert kein VoIP→HF-Mischweg. Vor allem
            # niemals globale TeamSpeak-/Mumble-Wiedergabe auf dem Desktop muten.
            return
        current_ids=set()
        for stream in self._read_sink_inputs():
            sid=str(stream.get("id",""))
            if not sid:
                continue
            current_ids.add(sid)

            # Only playback that is actually routed to FunkGateway_TX matters.
            if sink_id and stream.get("sink") != str(sink_id):
                continue
            if not self._is_known_voip_stream(stream):
                continue

            # Preserve streams which were already muted by the user/application.
            if stream.get("mute",False):
                continue
            if sid in self.parrot_muted_voip_streams:
                continue

            try:
                self._invalidate_voip_roger_routes()
                subprocess.run(
                    ["pactl","set-sink-input-mute",sid,"1"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=True,
                )
                self.parrot_muted_voip_streams.add(sid)
                name=stream.get("app") or stream.get("binary") or "VoIP"
                self.log(f"HF-Schutz: {name}-Wiedergabe vollständig stummgeschaltet (Stream {sid}).")
            except Exception as e:
                self.log(f"HF-Schutz: VoIP-Wiedergabestream {sid} konnte nicht stummgeschaltet werden: {e}")

        # Forget IDs of streams that vanished while Papagei was active.
        self.parrot_muted_voip_streams.intersection_update(current_ids)

    def routing_watchdog_tick(self):
        """Keep supported VoIP clients on the devices required by the active mode.

        PC-User and Funk-Papagei continuously follow the current system default
        input/output. Funk-Gateway and VoIP-Papagei use their dedicated virtual
        devices while their respective auto-routing option is enabled. This is
        intentionally independent of a running RF bridge so clients that start
        or reconnect after a mode change are corrected as well.
        """
        now=time.monotonic()
        if now-self.last_route_check < 1.5:
            return
        self.last_route_check=now
        self.voip_roger_route_cache = (None, 0.0)

        mode=self._mode()
        route_enabled=True
        if mode=="gateway":
            route_enabled=(not hasattr(self,"auto_route") or self.auto_route.isChecked())
        elif mode=="voip_parrot":
            route_enabled=(not hasattr(self,"voip_parrot_auto_route") or self.voip_parrot_auto_route.isChecked())

        # This is the central mode router. In PC-User it deliberately resolves
        # pactl's *current* defaults on every watchdog pass instead of remembering
        # EasyEffects or any other concrete device name.
        if route_enabled:
            self._route_voip_clients_for_mode(mode,log_changes=False)

        # The remaining checks below are RF-specific and only make sense while
        # the radio bridge exists.
        if not self.bridge:
            return

        # This must run even when automatic routing is disabled: a newly
        # created TeamSpeak/Mumble playback stream must not leak into RF while
        # the Papagei or an internal protected announcement is transmitting.
        self._sync_parrot_voip_playback_mute()

        # Legacy Gateway routing below is intentionally restricted to Gateway
        # mode. Otherwise Funk-Papagei could incorrectly pull VoIP audio back
        # onto FunkGateway_TX after the central router returned it to Desktop.
        if mode!="gateway":
            return
        if not hasattr(self, "auto_route") or not self.auto_route.isChecked():
            # Manual routing remains independent of Rogerbeep.
            if (
                hasattr(self, "voip_roger_enabled")
                and self.voip_roger_enabled.isChecked()
            ):
                route_stamp = time.monotonic()
                sink_id = self._funkgateway_sink_id()

                if sink_id is not None:
                    route_streams = self._read_sink_inputs()

                    platforms = self._voip_roger_routed_platforms(
                        streams=route_streams,
                        sink_id=sink_id,
                        cached_only=True,
                    )

                    self.voip_roger_route_cache = (
                        frozenset(platforms)
                        if platforms is not None else None,
                        route_stamp,
                    )

            return

        # Enforce playback and capture destinations for Gateway mode.
        self._route_voip_clients_for_mode("gateway",log_changes=False)

        sink_id=self._funkgateway_sink_id()
        if not sink_id:
            if not self.ensure_gateway_sink():
                return
            sink_id=self._funkgateway_sink_id()
            if not sink_id:
                return

        changed=False
        route_stamp = time.monotonic()
        route_streams = self._read_sink_inputs()

        for stream in route_streams:
            if not self._is_known_voip_stream(stream):
                continue

            if stream.get("sink") != sink_id:
                self.voip_roger_route_cache = (None, 0.0)
                route_stamp = None
                try:
                    subprocess.run(
                        ["pactl","move-sink-input",str(stream["id"]),"funkgateway_tx"],
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    name=stream.get("app") or stream.get("binary") or "Audioprogramm"
                    self.log(
                        f"Audio-Routing korrigiert: {name} "
                        f"(Stream {stream['id']}) -> FunkGateway_TX"
                    )
                    changed=True
                except Exception as e:
                    self.log(
                        f"Audio-Routing für Stream {stream['id']} fehlgeschlagen: {e}"
                    )

        if changed:
            self.refresh_audio_streams()
            self._sync_parrot_voip_playback_mute()
        elif route_stamp is not None:
            platforms = self._voip_roger_routed_platforms(
                streams=route_streams,
                sink_id=sink_id,
                cached_only=True,
            )

            self.voip_roger_route_cache = (
                frozenset(platforms)
                if platforms is not None else None,
                route_stamp,
            )

    def _source_hardware_ports(self, source_name):
        """Return [(port_name, description, availability)] for one Pulse/PipeWire source."""
        if not source_name:
            return []
        try:
            out=subprocess.check_output(
                ["env","LC_ALL=C","pactl","list","sources"], text=True, stderr=subprocess.DEVNULL
            )
        except Exception:
            return []
        in_source=False
        in_ports=False
        ports=[]
        for raw in out.splitlines():
            line=raw.rstrip()
            stripped=line.strip()
            if stripped.startswith("Name:"):
                name=stripped.split(":",1)[1].strip()
                in_source=(name == str(source_name))
                in_ports=False
                continue
            if not in_source:
                continue
            if stripped == "Ports:":
                in_ports=True
                continue
            if stripped.startswith("Active Port:") or stripped.startswith("Aktiver Port:"):
                in_ports=False
                continue
            if in_ports:
                m=re.match(r"^([A-Za-z0-9_.-]+):\s*(.+)$", stripped)
                if not m:
                    continue
                port=m.group(1)
                rest=m.group(2)
                # Keep the human-readable description before metadata in parentheses.
                desc=rest.split(" (",1)[0].strip() or port
                low=rest.lower()
                if "not available" in low or "nicht verfügbar" in low:
                    availability="nicht verfügbar"
                elif "available" in low or "verfügbar" in low:
                    availability="verfügbar"
                else:
                    availability="unbekannt"
                ports.append((port,desc,availability))
        return ports

    def _active_source_hardware_port(self, source_name):
        if not source_name:
            return ""
        try:
            out=subprocess.check_output(
                ["env","LC_ALL=C","pactl","list","sources"], text=True, stderr=subprocess.DEVNULL
            )
        except Exception:
            return ""
        in_source=False
        for raw in out.splitlines():
            stripped=raw.strip()
            if stripped.startswith("Name:"):
                in_source=(stripped.split(":",1)[1].strip() == str(source_name))
                continue
            if in_source and (stripped.startswith("Active Port:") or stripped.startswith("Aktiver Port:")):
                return stripped.split(":",1)[1].strip()
        return ""

    def _refresh_pc_hardware_ports(self):
        """Refresh the hardware route selector for the PC-User input only."""
        if not hasattr(self,"pc_hw_port") or not hasattr(self,"pc_parrot_input"):
            return
        source=self.pc_parrot_input.currentData()
        active=self._active_source_hardware_port(source)
        ports=self._source_hardware_ports(source)
        wanted=getattr(self,"_wanted_pc_hw_port",None) or self.pc_hw_port.currentData()
        self.pc_hw_port.blockSignals(True)
        self.pc_hw_port.clear()
        for port,desc,availability in ports:
            suffix=f" – {availability}" if availability else ""
            self.pc_hw_port.addItem(f"{desc} ({port}){suffix}",port)
        if wanted:
            i=self.pc_hw_port.findData(wanted)
            if i>=0:
                self.pc_hw_port.setCurrentIndex(i)
        elif active:
            i=self.pc_hw_port.findData(active)
            if i>=0:
                self.pc_hw_port.setCurrentIndex(i)
        self.pc_hw_port.blockSignals(False)
        self._wanted_pc_hw_port=None
        enabled=self.pc_hw_port_enable.isChecked()
        available=bool(ports)
        self.pc_hw_port.setEnabled(enabled and available)
        self.pc_hw_port_restore.setEnabled(enabled and available)
        self.pc_hw_port_watchdog.setEnabled(enabled and available)
        self.pc_hw_port_apply.setEnabled(enabled and available)
        if not ports:
            self.pc_hw_port_status.setText("Diese PC-Aufnahmequelle meldet keine umschaltbaren Hardware-Ports.")
        elif len(ports)==1:
            self.pc_hw_port_status.setText(f"Ein Hardware-Port erkannt: {ports[0][1]}. Aktuell aktiv: {active or 'unbekannt'}.")
        else:
            self.pc_hw_port_status.setText(f"{len(ports)} Hardware-Ports erkannt. Aktuell aktiv: {active or 'unbekannt'}.")

    def _pc_hw_port_enabled_changed(self, checked):
        self._refresh_pc_hardware_ports()
        if checked and self.pc_hw_port_restore.isChecked():
            self._apply_pc_hardware_port(log_result=False)

    def _apply_pc_hardware_port(self, log_result=False):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not self._is_pc_mode():
            return False
        if not hasattr(self,"pc_hw_port_enable") or not self.pc_hw_port_enable.isChecked():
            return False
        source=self.pc_parrot_input.currentData() if hasattr(self,"pc_parrot_input") else None
        port=self.pc_hw_port.currentData() if hasattr(self,"pc_hw_port") else None
        if not source or not port:
            if log_result:
                self.log("PC-Hardware-Port: Quelle oder Port fehlt.")
            return False
        try:
            subprocess.run(
                ["pactl","set-source-port",str(source),str(port)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
            )
            active=self._active_source_hardware_port(source)
            ok=(active==str(port))
            self.pc_hw_port_status.setText(
                f"Hardware-Port aktiv: {active or 'unbekannt'}" + ("" if ok else f" (gewünscht: {port})")
            )
            if log_result or ok:
                self.log(f"PC-Hardware-Port: {source} -> {port}" + ("" if ok else f"; aktiv gemeldet: {active or 'unbekannt'}"))
            return ok
        except Exception as e:
            self.pc_hw_port_status.setText(f"PC-Hardware-Port konnte nicht gesetzt werden: {e}")
            if log_result:
                self.log(f"PC-Hardware-Port konnte nicht gesetzt werden: {e}")
            return False

    def _watch_pc_hardware_port(self):
        """Pin the selected PC-User microphone route without touching radio RX settings."""
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not self._is_pc_mode():
            return
        if not hasattr(self,"pc_hw_port_enable") or not self.pc_hw_port_enable.isChecked():
            return
        if not self.pc_hw_port_watchdog.isChecked():
            return
        source=self.pc_parrot_input.currentData()
        wanted=self.pc_hw_port.currentData()
        if not source or not wanted:
            return
        active=self._active_source_hardware_port(source)
        if not active or active==str(wanted):
            return
        try:
            subprocess.run(
                ["pactl","set-source-port",str(source),str(wanted)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
            )
            now=self._active_source_hardware_port(source)
            if now==str(wanted):
                self.pc_hw_port_status.setText(f"Hardware-Port aktiv: {now} (Watchdog)")
                self.log(f"PC-Hardware-Port-Watchdog: {active} -> {wanted}")
            else:
                self.pc_hw_port_status.setText(
                    f"PC-Hardware-Port-Watchdog: aktiv {now or 'unbekannt'}, gewünscht {wanted}"
                )
        except Exception as e:
            self.pc_hw_port_status.setText(f"PC-Hardware-Port-Watchdog konnte Port nicht setzen: {e}")

    def _refresh_rx_hardware_ports(self):
        if not hasattr(self,"rx_hw_port"):
            return
        source=self.rx_source.currentData() if hasattr(self,"rx_source") else None
        wanted=(getattr(self,"rx_hw_port_target",None)
                or getattr(self,"_wanted_rx_hw_port",None)
                or self.rx_hw_port.currentData())
        self.rx_hw_port.blockSignals(True)
        self.rx_hw_port.clear()
        ports=self._source_hardware_ports(source)
        active=self._active_source_hardware_port(source)
        for port,desc,availability in ports:
            suffix=[]
            if port == active:
                suffix.append("aktiv")
            if availability == "nicht verfügbar":
                suffix.append("Treiber meldet nicht verfügbar")
            label=f"{desc} ({port})"
            if suffix:
                label += " – " + ", ".join(suffix)
            self.rx_hw_port.addItem(label,port)
        if wanted:
            i=self.rx_hw_port.findData(wanted)
            if i>=0:
                self.rx_hw_port.setCurrentIndex(i)
        elif active:
            i=self.rx_hw_port.findData(active)
            if i>=0:
                self.rx_hw_port.setCurrentIndex(i)
        self.rx_hw_port.blockSignals(False)
        if wanted and self.rx_hw_port.findData(wanted)>=0:
            self.rx_hw_port_target=str(wanted)
        self._wanted_rx_hw_port=None
        has_multiple=len(ports)>1
        enabled=self.rx_hw_port_enable.isChecked()
        self.rx_hw_port.setEnabled(enabled and bool(ports))
        self.rx_hw_port_restore.setEnabled(enabled and bool(ports))
        if hasattr(self,"rx_hw_port_watchdog"):
            self.rx_hw_port_watchdog.setEnabled(enabled and bool(ports))
        self.rx_hw_port_apply.setEnabled(enabled and bool(ports))
        if not ports:
            self.rx_hw_port_status.setText("Diese Aufnahmequelle meldet keine umschaltbaren Hardware-Ports.")
        elif has_multiple:
            self.rx_hw_port_status.setText(
                f"{len(ports)} Hardware-Ports erkannt. Aktuell aktiv: {active or 'unbekannt'}."
            )
        else:
            self.rx_hw_port_status.setText(
                f"Nur ein Hardware-Port erkannt ({ports[0][1]}). Eine feste Auswahl ist normalerweise nicht nötig."
            )

    def _rx_hw_port_selection_changed(self, *_args):
        """Persist a deliberate RX hardware-port choice immediately.

        The combo is signal-blocked while it is rebuilt, so this only runs for
        an actual user selection (or another explicit, unblocked change).  The
        watchdog therefore has a stable saved target across program restarts.
        """
        if not hasattr(self,"rx_hw_port"):
            return
        port=self.rx_hw_port.currentData()
        if not port:
            return
        self.rx_hw_port_target=str(port)
        self._wanted_rx_hw_port=str(port)
        self.save_cfg()
        if hasattr(self,"rx_hw_port_enable") and self.rx_hw_port_enable.isChecked():
            self._apply_rx_hardware_port(log_result=False)

    def _rx_hw_port_option_changed(self, *_args):
        """Save restore/watchdog options as soon as the user changes them."""
        self.save_cfg()

    def _rx_hw_port_enabled_changed(self, checked):
        self._refresh_rx_hardware_ports()
        self.save_cfg()
        if checked and self.rx_hw_port_restore.isChecked():
            self._apply_rx_hardware_port(log_result=False)

    def _apply_rx_hardware_port(self, log_result=False):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not hasattr(self,"rx_hw_port_enable") or not self.rx_hw_port_enable.isChecked():
            return False
        source=self.rx_source.currentData() if hasattr(self,"rx_source") else None
        port=(getattr(self,"rx_hw_port_target",None)
              or (self.rx_hw_port.currentData() if hasattr(self,"rx_hw_port") else None))
        if not source or not port:
            if log_result:
                self.log("RX-Hardware-Port: Quelle oder Port fehlt.")
            return False
        try:
            subprocess.run(
                ["pactl","set-source-port",str(source),str(port)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
            )
            active=self._active_source_hardware_port(source)
            ok=(active == str(port))
            self.rx_hw_port_status.setText(
                f"Hardware-Port aktiv: {active or 'unbekannt'}" + ("" if ok else f" (gewünscht: {port})")
            )
            if log_result or ok:
                self.log(f"RX-Hardware-Port: {source} -> {port}" + ("" if ok else f"; aktiv gemeldet: {active or 'unbekannt'}"))
            return ok
        except Exception as e:
            self.rx_hw_port_status.setText(f"Hardware-Port konnte nicht gesetzt werden: {e}")
            if log_result:
                self.log(f"RX-Hardware-Port konnte nicht gesetzt werden: {e}")
            return False

    def _watch_rx_hardware_port(self):
        """Keep a configured shared Mic/Line-In port pinned during radio operation."""
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not self._needs_radio_stack():
            return
        if not hasattr(self,"rx_hw_port_enable") or not self.rx_hw_port_enable.isChecked():
            return
        if hasattr(self,"rx_hw_port_watchdog") and not self.rx_hw_port_watchdog.isChecked():
            return
        source=self.rx_source.currentData() if hasattr(self,"rx_source") else None
        wanted=(getattr(self,"rx_hw_port_target",None)
                or getattr(self,"_wanted_rx_hw_port",None)
                or (self.rx_hw_port.currentData() if hasattr(self,"rx_hw_port") else None))
        if not source or not wanted:
            return
        active=self._active_source_hardware_port(source)
        if not active or active == str(wanted):
            return
        try:
            subprocess.run(
                ["pactl","set-source-port",str(source),str(wanted)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
            )
            now_active=self._active_source_hardware_port(source)
            if now_active == str(wanted):
                self.rx_hw_port_status.setText(f"Hardware-Port aktiv: {now_active} (Watchdog)")
                self.log(f"RX-Hardware-Port-Watchdog: {active} -> {wanted}")
            else:
                self.rx_hw_port_status.setText(
                    f"Hardware-Port-Watchdog: aktiv {now_active or 'unbekannt'}, gewünscht {wanted}"                )
        except Exception as e:
            self.rx_hw_port_status.setText(f"Hardware-Port-Watchdog konnte Port nicht setzen: {e}")

    def refresh_audio_devices(self):
        """Load real PipeWire/PulseAudio recording sources."""
        self.refresh_sinks()
        self.input_device.clear()
        if hasattr(self, "rx_source"):
            wanted_rx=getattr(self,"_wanted_rx_source",None) or self.rx_source.currentData()
            self.rx_source.clear()
        else:
            wanted_rx=None

        try:
            default_source=""
            try:
                default_source=subprocess.check_output(
                    ["pactl","get-default-source"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                ).strip()
            except Exception:
                pass

            out=subprocess.check_output(
                ["pactl","list","short","sources"],
                text=True,
                stderr=subprocess.DEVNULL,
            )

            sources=[]
            for line in out.splitlines():
                parts=line.split()
                if len(parts)<2:
                    continue
                source_name=parts[1]

                # Playback monitors are not microphones.
                if source_name.endswith(".monitor") or source_name == "funkgateway_rx_source":
                    continue

                sources.append(source_name)

            if not sources:
                self.input_device.addItem("Keine Mikrofonquelle gefunden",None)
                return

            for source_name in sources:
                label=source_name
                if source_name == default_source:
                    label += "  (Standard)"
                self.input_device.addItem(label,source_name)
                if hasattr(self, "rx_source"):
                    self.rx_source.addItem(label,source_name)

            if default_source:
                for i in range(self.input_device.count()):
                    if self.input_device.itemData(i) == default_source:
                        self.input_device.setCurrentIndex(i)
                        break
            if hasattr(self, "rx_source"):
                if wanted_rx:
                    i=self.rx_source.findData(wanted_rx)
                    if i>=0: self.rx_source.setCurrentIndex(i)
                elif default_source:
                    i=self.rx_source.findData(default_source)
                    if i>=0: self.rx_source.setCurrentIndex(i)
                self._wanted_rx_source=None
                self._refresh_rx_hardware_ports()
                if self.rx_hw_port_enable.isChecked() and self.rx_hw_port_restore.isChecked():
                    self._apply_rx_hardware_port(log_result=False)

        except Exception as e:
            self.input_device.addItem(
                "Mikrofonquellen konnten nicht gelesen werden",None
            )
            if hasattr(self, "rx_source"):
                self.rx_source.addItem("Funk-Eingangsquellen konnten nicht gelesen werden",None)
            self.log(f"Fehler beim Einlesen der Mikrofone: {e}")
    def refresh_sinks(self):
        wanted=getattr(self,"_wanted_sink",None) or self.target_sink.currentData()
        self.target_sink.clear()
        for name,label in list_sinks():
            if name not in ("funkgateway_tx","funkgateway_rx"): self.target_sink.addItem(label,name)
        if wanted:
            i=self.target_sink.findData(wanted)
            if i>=0: self.target_sink.setCurrentIndex(i)
        self._wanted_sink=None

    def create_sink(self):
        try: make_virtual_sink(); self.log("FunkGateway_TX ist bereit."); QMessageBox.information(self,"Audio","FunkGateway_TX ist bereit und kann als Audio-Ausgang gewählt werden.")
        except Exception as e: self.show_copyable_error("Audio",str(e))

    def _ptt_mode_allowed(self):
        """PTT darf ausschließlich in echten Funk-Betriebsarten aktiv sein."""
        try:
            return self._mode() in ("gateway", "radio_parrot")
        except Exception:
            return False

    def _cancel_voip_tx_session(self, reason=""):
        """Cancel VoIP transmission state without re-keying PTT."""
        session = getattr(self, "voip_tx_session", None)
        was_active = bool(session is not None and session.active)

        if session is not None:
            session.reset()

        proc = getattr(self, "voip_roger_proc", None)
        self.voip_roger_proc = None

        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception as e:
                self.log(f"VoIP-Rogerbeep-Abbruch: {e}")

        if was_active and reason:
            self.log(f"VoIP-Sendesitzung beendet: {reason}")

    def _shutdown_ptt(self):
        """PTT sicher freigeben und Objekt schließen, ohne Nicht-Funk-Modi zu belasten."""
        if getattr(
            self,
            "_restore_transmission_blocked",
            False,
        ):
            from .backup_ptt_shutdown import (
                shutdown_window_ptt,
            )

            shutdown_window_ptt(self)

            if hasattr(self, "tx_lbl"):
                self.tx_lbl.setText("● PTT AUS")

            return

        self._invalidate_voip_roger_routes()
        self._cancel_voip_tx_session("PTT-Hardwareabschaltung")
        ptt=getattr(self, "ptt", None)
        if ptt is not None:
            try:
                ptt.key(False)
            except Exception:
                pass
            try:
                ptt.close()
            except Exception:
                pass
        self.ptt=None
        self.tx=False
        self.tx_since=None
        if hasattr(self, "tx_lbl"):
            self.tx_lbl.setText("● PTT AUS")

    def _block_restore_transmission(self):
        """Latch transmission protection until process exit."""

        self._restore_transmission_blocked = True

    def create_ptt(self):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        self._invalidate_voip_roger_routes()
        if not self._ptt_mode_allowed():
            self._shutdown_ptt()
            self.log("PTT-Initialisierung in PC-/VoIP-Modus blockiert.")
            return
        if self.ptt:
            try: self.ptt.close()
            except Exception: pass
        method=self.ptt_method.currentText()
        if method=="Testmodus": self.ptt=DryPTT()
        elif method=="Serieller COM-Port":
            port=self.selected_port()
            if not port: raise RuntimeError("Bitte einen COM-/USB-Port auswählen.")
            self.ptt=SerialPTT(port,self.com_line.currentText(),self.invert.isChecked())
        elif method=="CM108/CM119 GPIO": self.ptt=CM108PTT(self.cm_dev.text().strip(),3,self.invert.isChecked())
        else: self.ptt=GPIOPTT(self.gpio_chip.text().strip(),self.gpio_line.value(),self.invert.isChecked())

    def _return_guard_kind_enabled(self,kind):
        if not self.return_guard_enabled.isChecked():
            return False
        mapping={
            "voip":self.return_after_voip,
            "beacon":self.return_after_beacon,
            "roger":self.return_after_roger,
            "protection":self.return_after_protection,
            "manual":self.return_after_manual,
            "parrot":self.parrot_return_guard if hasattr(self,"parrot_return_guard") else None,
        }
        if kind == "dtmf_ack":
            # Keep the same protection behavior as before, but identify the
            # actual cause correctly in the log.  While Funk-Papagei is active
            # its return-guard setting applies; otherwise use the generic
            # protection/announcement guard.
            box=(self.parrot_return_guard if (hasattr(self,"parrot_enabled")
                 and self.parrot_enabled.isChecked() and hasattr(self,"parrot_return_guard"))
                 else self.return_after_protection)
        else:
            box=mapping.get(kind)
        return bool(box and box.isChecked())

    def _start_return_guard(self,kind):
        if not kind or not self._return_guard_kind_enabled(kind):
            return
        ms=self.return_guard_ms.value()
        if ms <= 0:
            return
        now=time.monotonic()
        self.return_guard_tx_ended=now
        self.return_guard_until=now+(ms/1000.0)
        self.return_guard_candidate=False
        self.return_guard_rx_started=None
        self.return_guard_muted=True
        self._refresh_rx_forward_mute()
        self.log(f"Selbstrücklauf-Schutz gestartet nach {kind}: RX→VoIP für neue RX-Starts {ms} ms geschützt (Standard: 3500 ms).")

    def set_ptt(self,on):
        if on and getattr(
            self,
            "_restore_transmission_blocked",
            False,
        ):
            return

        if (
            not on
            and getattr(
                self,
                "_restore_transmission_blocked",
                False,
            )
        ):
            # Preserve the hardware handle and cached state
            # until strict shutdown has confirmed release.
            return

        if not on:
            self._cancel_voip_tx_session("PTT AUS")
        # PC-User und VoIP-Papagei dürfen niemals Funk-PTT ansteuern.
        if not self._ptt_mode_allowed():
            if getattr(self, "ptt", None) is not None:
                self._shutdown_ptt()
            else:
                self.tx=False
                self.tx_since=None
                if hasattr(self, "tx_lbl"):
                    self.tx_lbl.setText("● PTT AUS")
            if on:
                self.log("PTT-EIN ignoriert: aktuelle Betriebsart verwendet keine Funk-PTT.")
            return
        if self.tx==on: return
        if getattr(self, "ptt", None) is None:
            if not on:
                self.tx=False
                self.tx_since=None
                if hasattr(self, "tx_lbl"):
                    self.tx_lbl.setText("● PTT AUS")
                return
            self.log("PTT-EIN angefordert, aber kein PTT-Gerät initialisiert.")
            return
        try:
            if on and self.lead.value()>0:
                self.ptt.key(True); self.tx=True; self.tx_since=time.monotonic(); self.tx_lbl.setText("● PTT EIN / TX"); self.log("PTT EIN")
                time.sleep(self.lead.value()/1000)
            else:
                ending_kind=self.active_tx_kind if not on else None
                self.ptt.key(on); self.tx=on; self.tx_since=time.monotonic() if on else None
                self.tx_lbl.setText("● PTT EIN / TX" if on else "● PTT AUS"); self.log("PTT EIN" if on else "PTT AUS")
                if not on:
                    self._start_return_guard(ending_kind)
                    self.active_tx_kind=None
        except Exception as e: self.log(f"PTT-Fehler: {e}"); self.show_copyable_error("PTT-Fehler",str(e))

    def _tx_sink_index(self):
        """Return PipeWire/Pulse sink index of FunkGateway_TX."""
        try:
            r=subprocess.run(["pactl","list","sinks","short"],text=True,capture_output=True,timeout=3)
            for line in r.stdout.splitlines():
                parts=line.split("\t")
                if len(parts) >= 2 and parts[1].strip().lower() == "funkgateway_tx":
                    return int(parts[0])
        except Exception as e:
            if hasattr(self,"diagnostic_mode") and self.diagnostic_mode.isChecked():
                self.log(f"VoIP-HF-Sprachfilter: FunkGateway_TX konnte nicht ermittelt werden: {e}")
        return None

    def _tx_sink_input_apps(self):
        """Return normalized app descriptions attached to FunkGateway_TX."""
        sink_index=self._tx_sink_index()
        if sink_index is None:
            return []
        try:
            r=subprocess.run(["env","LC_ALL=C","pactl","list","sink-inputs"],text=True,capture_output=True,timeout=4)
        except Exception:
            return []

        entries=[]
        current=None
        for raw in r.stdout.splitlines()+["Sink Input #END"]:
            line=raw.strip()
            m=re.match(r"Sink Input #(.+)",line)
            if m:
                if current and current.get("sink") == sink_index:
                    desc=" ".join([
                        current.get("name",""),
                        current.get("binary",""),
                        current.get("appid",""),
                        current.get("media",""),
                    ]).lower()
                    entries.append(desc)
                current={"sink":None,"name":"","binary":"","appid":"","media":""}
                continue
            if current is None:
                continue
            if line.startswith("Sink:"):
                try:
                    current["sink"]=int(line.split(":",1)[1].strip())
                except Exception:
                    pass
            elif line.startswith('application.name = '):
                current["name"]=line.split("=",1)[1].strip().strip('"')
            elif line.startswith('application.process.binary = '):
                current["binary"]=line.split("=",1)[1].strip().strip('"')
            elif line.startswith('application.id = '):
                current["appid"]=line.split("=",1)[1].strip().strip('"')
            elif line.startswith('media.name = '):
                current["media"]=line.split("=",1)[1].strip().strip('"')
        return entries

    @staticmethod
    def _voip_app_kind(desc):
        d=(desc or "").lower()
        if (
            "funkgateway-mumble-rx" in d
            or "org.funkgateway.mumble_native" in d
        ):
            return "mumble_native"
        if "mumble" in d:
            return "mumble"
        if "teamspeak" in d or "ts3client" in d or "ts3" in d:
            return "teamspeak"
        return ""

    @staticmethod
    def _voip_roger_platform(stream):
        """Identify a playback platform independently of the VOX filter."""
        appid = str(stream.get("appid") or "").strip().lower()
        app = str(stream.get("app") or "").strip().lower()
        media = str(stream.get("media") or "").strip().lower()
        binary = str(stream.get("binary") or "").strip().lower()

        native_ids = {
            "org.funkgateway.mumble_native": "mumble_native",
            "org.funkgateway.frn": "frn",
            "org.funkgateway.zello": "zello",
        }

        native_names = {
            "funkgateway-mumble-rx": "mumble_native",
            "funkgateway-frn-rx": "frn",
            "funkgateway-zello-rx": "zello",
        }

        if appid in native_ids:
            return native_ids[appid]

        if binary == "pacat" and app == media:
            if app in native_names:
                return native_names[app]

        # Never mistake unidentified gateway helper streams
        # for external voice applications.
        if (
            appid.startswith("org.funkgateway.")
            or app.startswith("funkgateway")
            or binary in ("pacat", "parec", "paplay")
        ):
            return None

        desc = " ".join((appid, app, binary))

        if "teamspeak" in desc or "ts3client" in desc:
            return "teamspeak"

        if "mumble" in desc:
            return "mumble_external"

        return None

    def _voip_roger_routed_platforms(
        self, streams=None, sink_id=None, *, cached_only=False
    ):
        """Identify eligible playback platforms on FunkGateway TX.

        A set contains identified, unmuted playback platforms.
        None indicates ambiguous or unavailable routing information.
        This does not establish actual speech activity.
        """
        try:
            if cached_only:
                if sink_id is None or streams is None:
                    return None
            else:
                if sink_id is None:
                    sink_id = self._funkgateway_sink_id()

                if sink_id is None:
                    return None

                if streams is None:
                    streams = self._read_sink_inputs()

            if not streams:
                return None

            platforms = set()

            for stream in streams:
                if not stream.get("sink"):
                    return None

                if str(stream["sink"]) != str(sink_id):
                    continue

                if stream.get("mute_known") is not True:
                    return None

                if stream.get("mute") is True:
                    continue

                corked = stream.get("corked")

                if corked is None:
                    return None

                if corked is True:
                    continue

                platform = self._voip_roger_platform(stream)

                if platform is None:
                    return None

                platforms.add(platform)

            return platforms

        except Exception:
            return None

    def _invalidate_voip_roger_routes(self, *_args):
        """Discard cached routing information without system queries."""
        self.voip_roger_route_cache = (None, 0.0)

    def _voip_roger_cached_routes(self):
        """Return recent TX routing data without system queries."""
        if self._mode() != "gateway" or not self.bridge:
            return None

        platforms, stamp = getattr(
            self, "voip_roger_route_cache", (None, 0.0)
        )

        age = time.monotonic() - stamp

        if platforms is None or not 0 <= age <= 2.5:
            return None

        return set(platforms)

    def _voip_speaker_snapshot(self):
        """Return cached speaker states without network queries.

        True: active remote speaker or pending receive audio.
        False: no current speaker detected.
        None: status unavailable or receive audio disabled.
        """
        from funkgateway.native_audio_output import playback_output_ready

        now = time.monotonic()

        result = {
            "teamspeak": None,
            "mumble_external": None,
            "mumble_native": None,
            "frn": None,
            "zello": None,
        }

        # External clients: accept only sufficiently recent data.
        for key, enabled, max_age in (
            ("teamspeak", self.ts_enabled, 2.0),
            ("mumble_external", self.mumble_enabled, 3.0),
        ):
            if not enabled.isChecked():
                continue

            names, stamp = self.voip_speaker_cache.get(
                key, (None, 0.0)
            )

            if (
                names is not None
                and 0 <= now - stamp <= max_age
            ):
                result[key] = bool(names)

        # Native Mumble.
        try:
            panel = getattr(self, "mumble_native_panel", None)
            client = panel.client if panel is not None else None

            if (
                client is not None
                and client.connected
                and not client._stop.is_set()
                and client._playback_enabled
                and playback_output_ready(client._playback_stream)
                and client._playback_volume > 0
            ):
                result["mumble_native"] = bool(
                    client.active_playback_speakers()
                )
        except Exception:
            result["mumble_native"] = None

        # Native FRN: speaker state and pending audio.
        try:
            panel = getattr(self, "frn_panel", None)
            client = panel.client if panel is not None else None

            if (
                panel is not None
                and panel.connected
                and client is not None
                and client.cfg.audio_enabled
                and not client.stop_evt.is_set()
                and not client.local_deaf
                and playback_output_ready(client.output_stream)
            ):
                result["frn"] = bool(
                    panel.talker_name
                    or not client.play_queue.empty()
                )
        except Exception:
            result["frn"] = None

        # Native Zello: stream state and pending audio.
        try:
            panel = getattr(self, "zello_panel", None)

            if (
                panel is not None
                and panel.connected
                and panel.channel_online
                and not panel._rx_deafened
                and not panel._audio_stop.is_set()
                and panel._audio_thread is not None
                and panel._audio_thread.is_alive()
                and panel.playback_ready()
            ):
                result["zello"] = bool(
                    panel.talker_name
                    or panel._streams
                    or not panel._audio_queue.empty()
                )
        except Exception:
            result["zello"] = None

        return result

    def _cache_live_mumble_speakers(self, speakers):
        """Reuse live speakers with validated recent connection context."""
        now = time.monotonic()

        own_name, stamp = getattr(
            self, "_mumble_roger_context", (None, 0.0)
        )

        previous, previous_stamp = self.voip_speaker_cache.get(
            "mumble_external", (None, 0.0)
        )

        names = None

        if (
            self.mumble_enabled.isChecked()
            and own_name
            and 0 <= now - stamp <= 3.0
            and previous is not None
            and 0 <= now - previous_stamp <= 3.0
            and isinstance(speakers, (list, tuple))
            and all(
                isinstance(name, str) and name.strip()
                for name in speakers
            )
        ):
            names = tuple(
                name.strip()
                for name in speakers
                if name.strip().casefold() != own_name
            )

        self.voip_speaker_cache["mumble_external"] = (
            names, now
        )

    def _confirmed_voip_speakers_now(self, kinds):
        """Query live speaker state for VoIP clients currently on FunkGateway_TX."""
        confirmed=[]
        errors=[]

        if "mumble_native" in kinds:
            panel = getattr(self, "mumble_native_panel", None)

            if panel is not None and panel.client.connected:
                try:
                    speakers = panel.client.active_playback_speakers()

                    if speakers:
                        confirmed.extend(
                            f"Mumble nativ: {name}"
                            for name in speakers
                        )

                except Exception as e:
                    errors.append(f"Mumble nativ: {e}")

            else:
                errors.append("Native Mumble-Verbindung nicht aktiv")

        if "mumble" in kinds:
            if hasattr(self,"mumble_enabled") and self.mumble_enabled.isChecked():
                try:
                    speakers=self.mumble_local.talking_users()
                    self._cache_live_mumble_speakers(speakers)

                    if speakers:
                        confirmed.extend([f"Mumble: {x}" for x in speakers])
                except Exception as e:
                    self._mumble_roger_context = (None, 0.0)
                    self.voip_speaker_cache["mumble_external"] = (
                        None, time.monotonic()
                    )
                    errors.append(f"Mumble: {e}")
            else:
                errors.append("Mumble-Modul ist ausgeschaltet")

        if "teamspeak" in kinds:
            if hasattr(self,"ts_enabled") and self.ts_enabled.isChecked():
                try:
                    self._configure_teamspeak()
                    speakers=self.ts_client.speakers()

                    # Reuse validated remote speaker information.
                    self.voip_speaker_cache["teamspeak"] = (
                        self.ts_client.remote_speakers(),
                        time.monotonic(),
                    )

                    if speakers:
                        confirmed.extend([f"TeamSpeak: {x}" for x in speakers])
                except Exception as e:
                    self.voip_speaker_cache["teamspeak"] = (
                        None, time.monotonic()
                    )
                    errors.append(f"TeamSpeak: {e}")
            else:
                errors.append("TeamSpeak-Modul ist ausgeschaltet")

        return confirmed,errors

    def _voip_hf_voice_allowed(self):
        """Block pure TS/Mumble client tones when no actual speaker is reported."""
        if not hasattr(self,"voip_hf_voice_filter") or not self.voip_hf_voice_filter.isChecked():
            return True,"Filter aus"

        apps=self._tx_sink_input_apps()
        if not apps:
            return True,"keine Sink-Inputs erkannt"

        kinds=[]
        non_voip=[]
        for desc in apps:
            kind=self._voip_app_kind(desc)
            if kind:
                kinds.append(kind)
            else:
                non_voip.append(desc)

        if non_voip:
            # FunkGateway is intentionally generic. Do not block unrelated apps.
            return True,"Nicht-VoIP-Stream am FunkGateway_TX"
        if not kinds:
            return True,"keine VoIP-Streams erkannt"

        confirmed,errors=self._confirmed_voip_speakers_now(set(kinds))
        if confirmed:
            return True,", ".join(confirmed)

        detail="kein aktiver Sprecher gemeldet"
        if errors:
            detail += " (" + "; ".join(errors) + ")"
        return False,detail

    def _voip_roger_context_allowed(self):
        """Check operating and protection state without system queries."""
        now = time.monotonic()

        return bool(
            self._mode() == "gateway"
            and self.bridge
            and getattr(self, "_failed_audio_bridge", None) is not self.bridge
            and self.ptt
            and self.tx
            and self.tx_since is not None
            and now - self.tx_since < self.tot.value()
            and self.voip_roger_enabled.isChecked()
            and not self.protection_muted
            and not self.protection_announcement_busy
            and not self.rf_exclusive_active
            and not self.roger_busy
            and not self.parrot_enabled.isChecked()
            and not self.tx_source_hint
            and self.active_tx_kind == "voip"
            and not (
                self.mumble_room_guard_until
                and now < self.mumble_room_guard_until
            )
        )

    def _voip_roger_active_platforms(self):
        """Identify confirmed speech on eligible routed platforms."""
        routes = self._voip_roger_cached_routes()

        if not routes:
            return set()

        snapshot = self._voip_speaker_snapshot()

        if any(snapshot.get(key) is None for key in routes):
            return set()

        active = {
            key for key in routes
            if snapshot.get(key) is True
        }

        if any(
            key not in self.voip_roger_platforms
            or not self.voip_roger_platforms[key].isChecked()
            for key in active
        ):
            return set()

        return active

    def _stop_voip_roger_playback(self):
        """Stop only the independent VoIP Rogerbeep process."""
        proc = self.voip_roger_proc
        self.voip_roger_proc = None

        if proc is not None and proc.poll() is None:
            proc.kill()

    def _prepare_voip_roger_file(self):
        """Prepare audio independently of the conventional RF Rogerbeep."""
        kind = self.voip_roger_type.currentText()
        target = Path(ROGER_FILE).with_name("voip_roger.wav")
        freq = self.voip_roger_freq.value()

        if kind == "CW K (-.-)":
            make_cw("K", target, self.voip_roger_wpm.value(), freq)
        elif kind == "Kurzer Einzelton":
            make_roger_tone(target, "single", freq)
        elif kind == "Doppelton":
            make_roger_tone(target, "double", freq)
        elif kind == "Eigene WAV-Datei":
            target = Path(self.voip_roger_wav.text().strip())
        else:
            raise RuntimeError("Unbekannter VoIP-Rogerbeep-Typ.")

        if not target.is_file():
            raise RuntimeError("Keine gueltige VoIP-Rogerbeep-WAV.")

        return target

    def _voip_roger_release(self, reason=""):
        """End the session without ever re-keying the transmitter."""
        self._cancel_voip_tx_session(reason)

        if self.tx and self.active_tx_kind == "voip":
            self.set_ptt(False)

    def _schedule_voip_roger_tick(self):
        session = self.voip_tx_session
        token = session.generation

        QTimer.singleShot(
            50, lambda t=token: self._voip_roger_tick(t)
        )

    def _voip_roger_tick(self, token):
        session = self.voip_tx_session

        if not session.valid_generation(token):
            return

        try:
            if not self._voip_roger_context_allowed():
                self._voip_roger_release("Schutz oder Betriebsart")
                return

            if session.audio_active:
                return

            now = time.monotonic()
            routes = self._voip_roger_cached_routes()
            snapshot = self._voip_speaker_snapshot()

            if routes is None:
                self._voip_roger_release("Routingstatus unbekannt")
                return

            relevant = session.platforms | routes

            # Platform permissions apply to session participants,
            # not to unrelated silent playback streams.
            if any(
                key not in self.voip_roger_platforms
                or not self.voip_roger_platforms[key].isChecked()
                for key in session.platforms
            ):
                self._voip_roger_release(
                    "Rogerbeep fuer Sendeplattform deaktiviert"
                )
                return

            # Monitor every relevant speaker, including platforms
            # whose own Rogerbeep permission is disabled.
            if any(
                key not in self.voip_roger_platforms
                or snapshot.get(key) is None
                for key in relevant
            ):
                self._voip_roger_release("Sprecherstatus nicht eindeutig")
                return

            if session.phase == "waiting":
                if not session.due(now):
                    self._schedule_voip_roger_tick()
                    return

                if any(snapshot.get(key) is True for key in relevant):
                    if now >= session.deadline + 3.0:
                        self._voip_roger_release(
                            "Sprecherstatus blieb aktiv"
                        )
                        return

                    self._schedule_voip_roger_tick()
                    return

                if session.roger_started:
                    self._voip_roger_release(
                        "Kein neuer bestaetigter Audiodurchgang"
                    )
                    return

                sink = self.target_sink.currentData()

                if not sink:
                    self._voip_roger_release("Kein Funkgeraete-Ausgang")
                    return

                path = self._prepare_voip_roger_file()
                volume = int(
                    65536 * self.voip_roger_volume.value() / 100
                )

                if not session.start_roger():
                    self._voip_roger_release("Ungueltiger Roger-Zustand")
                    return

                self.voip_roger_proc = subprocess.Popen(
                    [
                        "paplay",
                        get_audio_latency().pacat_argument(),
                        f"--device={sink}",
                        f"--volume={volume}",
                        str(path),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )

                self.log(
                    "VoIP-Rogerbeep gestartet: "
                    + ", ".join(sorted(session.platforms))
                )

            elif session.phase == "roger":
                if any(snapshot.get(key) is True for key in relevant):
                    self._stop_voip_roger_playback()
                    session.resume(set(), confirmed_audio=False)
                    session.silence()
                    session.wait_for_roger(
                        now, self.voip_roger_delay.value()
                    )
                    self._schedule_voip_roger_tick()
                    return

                proc = self.voip_roger_proc

                if proc is None:
                    self._voip_roger_release("Wiedergabeprozess fehlt")
                    return

                result = proc.poll()

                if result is not None:
                    self.voip_roger_proc = None

                    if result != 0:
                        self._voip_roger_release(
                            f"Wiedergabefehler: {result}"
                        )
                        return

                    session.finish_roger(
                        now, self.voip_roger_tail.value()
                    )

            elif session.phase == "tail":
                if any(snapshot.get(key) is True for key in relevant):
                    session.resume(set(), confirmed_audio=False)
                    session.silence()
                    session.wait_for_roger(
                        now, self.voip_roger_delay.value()
                    )
                    self._schedule_voip_roger_tick()
                    return

                if session.due(now):
                    self._voip_roger_release("Rogerbeep abgeschlossen")
                    return

            else:
                return

            self._schedule_voip_roger_tick()

        except Exception as exc:
            self.log(f"VoIP-Rogerbeep-Fehler: {exc}")
            self._voip_roger_release("Wiedergabe- oder Statusfehler")

    def _try_arm_voip_tx_session(self):
        """Recognize delayed speaker state during existing VoIP audio."""
        if not self.outgoing_audio_active:
            return

        if self.voip_tx_session.active:
            return

        if not self._voip_roger_context_allowed():
            return

        self._update_voip_tx_session(True)

    def _update_voip_tx_session(self, active):
        """Return True when the session owns the audio-end PTT decision."""
        session = self.voip_tx_session

        if not self._voip_roger_context_allowed():
            self._cancel_voip_tx_session()
            return False

        if active:
            platforms = self._voip_roger_active_platforms()

            if not platforms:
                self._cancel_voip_tx_session()
                return False

            if session.active:
                self._stop_voip_roger_playback()
                session.resume(platforms)
            else:
                session.begin(platforms, time.monotonic())

            return False

        if not session.active:
            return False

        if session.phase != "speech":
            return True

        session.silence()

        if session.wait_for_roger(
            time.monotonic(), self.voip_roger_delay.value()
        ):
            self._schedule_voip_roger_tick()
            return True

        return False

    def _on_bridge_audio_activity(self, active):
        bridge = self.bridge

        if bridge is None or self.sender() is not bridge.signals:
            return

        if getattr(self, "_failed_audio_bridge", None) is bridge:
            return

        self.on_audio_activity(active)

    def _on_bridge_audio_error(self, error):
        bridge = self.bridge

        if bridge is None or self.sender() is not bridge.signals:
            return

        self._failed_audio_bridge = bridge
        self.outgoing_audio_active = False
        self._invalidate_voip_roger_routes()
        self._cancel_voip_tx_session("AudioBridge-Fehler")

        if self.tx and self.active_tx_kind == "voip":
            self.set_ptt(False)

        self.log(f"Audiofehler: {error}")

    def on_audio_activity(self,active):
        if hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked():
            # Fremdes VoIP darf weder eine laufende Papagei-Aufnahme noch die
            # Warte-/Wiedergabephase unterbrechen. Interne Papagei-/Baken-Audios
            # bleiben erlaubt.
            internal_parrot_audio = self.tx_source_hint in ("parrot","beacon")
            block_external = bool(self.parrot_mute_voip.isChecked() or self.parrot_cycle_active)
            if active and block_external and not internal_parrot_audio:
                self.outgoing_audio_active=False
                if self.diagnostic_mode.isChecked():
                    self.log("Papagei: externes VoIP→HF während Papageizyklus blockiert.")
                return
        self.outgoing_audio_active=bool(active)
        if self.mumble_room_guard_until and time.monotonic() < self.mumble_room_guard_until:
            if self.ptt and not self.protection_announcement_busy:
                self.set_ptt(False)
            return
        if self.protection_announcement_busy:
            return
        if self.protection_muted:
            if self.ptt: self.set_ptt(False)
            return
        if self.roger_busy:
            # Keep PTT under Rogerbeep control. If computer audio starts during
            # the beep, _finish_roger leaves PTT keyed for that audio.
            return

        if active:
            allowed,detail=self._voip_hf_voice_allowed()
            if not allowed:
                if self.ptt:
                    self.set_ptt(False)
                now=time.monotonic()
                if (self.voip_hf_last_decision != detail
                        or now-self.voip_hf_last_block_log >= 10.0):
                    self.log("VoIP-HF-Sprachfilter: Audio blockiert – " + detail + ".")
                    self.voip_hf_last_block_log=now
                    self.voip_hf_last_decision=detail
                return
            self.voip_hf_last_decision=""
            self.active_tx_kind=self.tx_source_hint or "voip"

            # Preserve the existing PTT admission and voice filter.
            self.set_ptt(True)

            if self.voip_tx_session.active:
                self._stop_voip_roger_playback()

            self._update_voip_tx_session(True)
            return

        if self._update_voip_tx_session(False):
            return

        self.set_ptt(False)

    def on_tx_clipping(self,percent):
        percent=int(percent)
        self.tx_clip_label.setText(f"TX Clipping: {percent} %")
        if percent > 0:
            self.tx_clip_label.setStyleSheet("font-weight: bold;")
        else:
            self.tx_clip_label.setStyleSheet("")

    def choose_roger_wav(self):
        p,_=QFileDialog.getOpenFileName(self,"Rogerbeep-WAV wählen","","WAV (*.wav)")
        if p:
            self.roger_wav.setText(p); self.save_cfg()

    def _sync_native_mumble_radio_tx(self, active):
        """Send validated RF RX to the integrated Mumble client in radio modes."""
        panel = getattr(self, "mumble_native_panel", None)
        if panel is None:
            return
        wanted = bool(
            active and self._mode() in ("gateway", "radio_parrot")
            and self.rx_detector is not None
            and not self.protection_muted
            and not self.return_guard_muted
            and not self.return_guard_candidate
            and not self.outgoing_audio_active
            and not self.dtmf_control_rx_active
            and not self.roger_busy
            and not getattr(self, "parrot_playing", False)
            and not getattr(self, "parrot_beacon_in_progress", False)
            and panel.client.connected
            and not panel.self_mute.isChecked()
            and not panel.self_deaf.isChecked()
            and not getattr(panel, "_server_mute", False)
            and not getattr(panel, "_server_deaf", False)
        )
        panel.client.set_gateway_rx(wanted)
        # Papagei normally silences RX forwarding. Native Mumble needs
        # the RX virtual source to carry audio; other protection mutes remain.
        if self._mode()=="radio_parrot" and self.rx_detector is not None:
            self._refresh_rx_forward_mute()

    def _set_big_rx_status(self,active,blocked=False):
        self._sync_native_mumble_radio_tx(bool(active) and not blocked)
        # A protection state has priority over the ordinary RX/free display.
        # This avoids the misleading situation where the start page says
        # "FUNK KANAL FREI" although the gateway is intentionally still muted.
        if self.protection_muted:
            if self.protection_reason == "Dauer-RX":
                if active:
                    text="STÖRUNG WEITERHIN VORHANDEN"
                    border="#9b1c1c"
                elif self.protection_waiting_for_rx_free and self.protection_rx_free_since is not None:
                    text="PRÜFE, OB STÖRUNG BEENDET IST …"
                    border="#8a6d1d"
                else:
                    text="STÖRUNG NOCH NICHT GEKLÄRT"
                    border="#8a6d1d"
            elif self.protection_reason == "Störungsraum":
                text="GATEWAY IM STÖRUNGSRAUM"
                border="#8a6d1d"
            else:
                text="SCHUTZ AKTIV – GATEWAY GEMUTET"
                border="#8a6d1d"
            self.funk_rx_big.setText(text)
            self.funk_rx_big.setStyleSheet(
                f"font-size: 25px; font-weight: bold; padding: 12px; "
                f"border: 3px solid {border}; border-radius: 8px;"
            )
            return
        if blocked:
            self.funk_rx_big.setText("FUNK RX SPERRZEIT")
            self.funk_rx_big.setStyleSheet("font-size: 28px; font-weight: bold; padding: 12px; border: 2px solid #8a6d1d; border-radius: 8px;")
        elif active:
            self.funk_rx_big.setText("FUNKEMPFANG AKTIV")
            self.funk_rx_big.setStyleSheet("font-size: 28px; font-weight: bold; padding: 12px; border: 3px solid #b36b00; border-radius: 8px;")
        else:
            self.funk_rx_big.setText("FUNK KANAL FREI")
            self.funk_rx_big.setStyleSheet("font-size: 28px; font-weight: bold; padding: 12px; border: 2px solid #555; border-radius: 8px;")

    def on_rx_db_level(self, db):
        self.rx_last_db=float(db)
        self.rx_db_label.setText(f"RX Pegel: {db:.1f} dBFS")
        # A level above the protection-free threshold invalidates an in-progress
        # safe-unmute free period even if RX briefly reported "frei".
        if (self.protection_waiting_for_rx_free and self.protection_muted and
                self.protection_reason in ("Dauer-RX","Selbstrücklauf") and
                self.rx_last_db > self.protect_free_threshold.value()):
            self.protection_rx_free_since=None
            self._set_big_rx_status(bool(self.rx_was_active))

    def _return_guard_tick(self,now):
        if not self.return_guard_muted:
            return
        if self.return_guard_candidate:
            # Ein innerhalb des Schutzfensters begonnener RX bleibt bis zu seinem
            # tatsächlichen Ende stumm, auch wenn die Zeit inzwischen abgelaufen ist.
            return
        if now >= self.return_guard_until:
            self.return_guard_muted=False
            self._refresh_rx_forward_mute()
            if self.diagnostic_mode.isChecked():
                self.log("Selbstrücklauf-Schutz beendet: kein RX innerhalb des Schutzfensters.")

    def _register_return_event(self,duration_ms):
        now=time.monotonic()
        window=self.return_window_s.value()
        self.return_events=[t for t in self.return_events if now-t <= window]
        self.return_events.append(now)
        count=len(self.return_events)
        self.log(f"Selbstrücklauf erkannt: RX-Dauer {duration_ms:.0f} ms – Ereignis {count}/{self.return_count_limit.value()} innerhalb {window} s.")
        if self.return_escalate.isChecked() and count >= self.return_count_limit.value() and not self.protection_muted:
            self.return_events.clear()
            self.mute_gateway("Selbstrücklauf",self.protect_mute_wav.text())
            if self.return_move_rooms.isChecked():
                ts_moved=self._auto_move_to_disturbance_room()
                mumble_moved=self._auto_move_to_mumble_disturbance_room()
                if ts_moved or mumble_moved:
                    self.protection_last_room_announcement=now
                    if self.protect_room_wav.text().strip():
                        self.play_protection_announcement(self.protect_room_wav.text(),"Gateway im Störungsraum")
            if self.protect_auto_unmute.isChecked():
                self.protection_unmute_due=now+self.protect_unmute_seconds.value()
                self.protection_waiting_for_rx_free=self.protect_require_rx_free.isChecked()

    def _announce_lost_passage(self):
        p=self.return_lost_wav.text().strip()
        if not p:
            self.log("Verlorener Durchgang: keine Hinweis-WAV gewählt; keine HF-Ansage gesendet.")
            return
        if self.rx_was_active or self.tx or self.outgoing_audio_active:
            QTimer.singleShot(500,self._announce_lost_passage)
            return
        self.log("Verlorener Durchgang: Wiederholungsansage wird über HF gesendet.")
        self.play_protection_announcement(p,"Durchgang nicht übertragen – bitte wiederholen")

    def _parrot_busy(self):
        return bool(self.parrot_recording or self.parrot_playing or self.parrot_beacon_in_progress or self.tx or self.outgoing_audio_active)

    def _parrot_channel_busy(self):
        return bool(self.rx_was_active or self._parrot_busy() or self.protection_muted or self.protection_announcement_busy or self.roger_busy or self.return_guard_muted)

    def _parrot_mode_toggled(self,enabled):
        # Checkbox und Betriebsart bleiben immer synchron – unabhängig davon,
        # ob der Papagei manuell, per DTMF oder aus einem Assistenten geschaltet wird.
        # EIN -> Funk-Papagei, AUS -> Funk-Gateway.
        if enabled and not self._is_radio_parrot_mode():
            idx=self.operating_mode.findData("radio_parrot")
            if idx>=0 and self.operating_mode.currentIndex()!=idx:
                self.operating_mode.setCurrentIndex(idx)
        elif (not enabled) and self._is_radio_parrot_mode():
            idx=self.operating_mode.findData("gateway")
            if idx>=0 and self.operating_mode.currentIndex()!=idx:
                self.operating_mode.setCurrentIndex(idx)

        # Harte Modustrennung: außerhalb der Betriebsart Funk-Papagei dürfen
        # weder RX-Capture noch Papageibake weiterlaufen.
        if not self._is_radio_parrot_mode():
            self._stop_parrot_capture()
            self.parrot_pending_beacon=False
            self.parrot_beacon_free_since=None
            return

        # Recalculate the whole FunkGateway_TX.monitor -> radio bridge first.
        # Papagei isolation must be active before any acknowledgement/replay.
        self._set_tx_forward_muted(False)
        if enabled:
            self._ensure_parrot_capture()
            self._sync_parrot_voip_playback_mute()
            with self.parrot_capture_lock:
                self.parrot_prebuffer.clear()

            # If Papagei is enabled by *91# while that same RF carrier is still
            # active, ignore the rest of that control transmission completely.
            if getattr(self,"dtmf_session_active",False) or self.rx_was_active:
                self.dtmf_parrot_wait_rx_free=True
                self.log("Papagei: Aktivierung per DTMF – warte bis Funkende; Steuerdurchgang wird nicht aufgenommen.")
            else:
                self.dtmf_parrot_wait_rx_free=False
        else:
            self.dtmf_parrot_wait_rx_free=False
            self._stop_parrot_capture()
            self._sync_parrot_voip_playback_mute()
            # Now that Papagei is off, release the mixed TX bridge unless a
            # protection state still requires it to remain muted.
            self._set_tx_forward_muted(False)

    def _ensure_parrot_capture(self):
        """Start one continuous raw RX capture used as the Papagei prebuffer."""
        if getattr(self, "_restore_transmission_blocked", False):
            return

        if not self._is_radio_parrot_mode():
            return False
        if not hasattr(self,"parrot_enabled") or not self.parrot_enabled.isChecked():
            return False

        src=self.rx_source.currentData() if hasattr(self,"rx_source") else None
        if not src:
            src=self.rx_source.currentText().strip() if hasattr(self,"rx_source") else ""
        if not src:
            self.log("Papagei: RX-Vorlaufpuffer wartet – keine RX-Quelle gewählt.")
            return False

        if self.parrot_capture_proc and self.parrot_capture_proc.poll() is None:
            if self.parrot_capture_source == src:
                return True
            self._stop_parrot_capture()

        self.parrot_capture_stop.clear()
        self.parrot_capture_source=src
        with self.parrot_capture_lock:
            self.parrot_prebuffer.clear()

        try:
            proc=subprocess.Popen(
                ["parec",get_audio_latency().parec_argument(),f"--device={src}","--format=s16le","--rate=48000","--channels=1"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0
            )
            self.parrot_capture_proc=proc
        except Exception as e:
            self.parrot_capture_proc=None
            self.log(f"Papagei: RX-Vorlaufpuffer konnte nicht gestartet werden: {e}")
            return False

        def worker():
            proc_local=proc
            try:
                while not self.parrot_capture_stop.is_set() and proc_local.poll() is None:
                    chunk=proc_local.stdout.read(4096)
                    if not chunk:
                        if proc_local.poll() is not None:
                            break
                        continue
                    with self.parrot_capture_lock:
                        # Während eigener Aussendungen keinen Rücklauf in den
                        # Vorlaufpuffer aufnehmen.
                        if (
                            not self.parrot_playing
                            and not self.parrot_beacon_in_progress
                            and not self.outgoing_audio_active
                            and not getattr(self,"dtmf_session_active",False)
                            and not getattr(self,"dtmf_parrot_wait_rx_free",False)
                            and not self.tx
                        ):
                            self.parrot_prebuffer.extend(chunk)
                            excess=len(self.parrot_prebuffer)-self.parrot_capture_max_bytes
                            if excess > 0:
                                del self.parrot_prebuffer[:excess]

                        if (self.parrot_recording or self.parrot_guard_buffering) and self.parrot_raw_handle:
                            try:
                                self.parrot_raw_handle.write(chunk)
                            except Exception:
                                pass
            except Exception:
                pass

        self.parrot_capture_thread=threading.Thread(
            target=worker,
            name="FunkGateway-Papagei-RX-Puffer",
            daemon=True
        )
        self.parrot_capture_thread.start()
        self.log(f"Papagei: RX-Vorlaufpuffer aktiv ({src}, max. 5 s).")
        return True

    def _stop_parrot_capture(self):
        self.parrot_capture_stop.set()

        proc=self.parrot_capture_proc
        self.parrot_capture_proc=None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1)
            except Exception:
                try: proc.kill()
                except Exception: pass

        th=self.parrot_capture_thread
        self.parrot_capture_thread=None
        if th and th.is_alive():
            try: th.join(timeout=1)
            except Exception: pass

        with self.parrot_capture_lock:
            try:
                if self.parrot_raw_handle and self.parrot_guard_buffering:
                    self.parrot_raw_handle.close()
            except Exception:
                pass
            if self.parrot_guard_buffering:
                self.parrot_raw_handle=None
            self.parrot_prebuffer.clear()
        self.parrot_guard_buffering=False
        self.parrot_guard_prebuffer_bytes=0
        self.parrot_capture_source=None

    def _parrot_prebuffer_snapshot(self):
        wanted_ms=self.parrot_rx_prebuffer_ms.value()
        wanted_bytes=int(96000*wanted_ms/1000)
        if wanted_bytes <= 0:
            return b""
        with self.parrot_capture_lock:
            return bytes(self.parrot_prebuffer[-wanted_bytes:])

    def _parrot_begin_guard_candidate(self,now):
        """Buffer an RX that starts inside the return-guard window."""
        if not self._ensure_parrot_capture():
            self.log("Papagei: Schutzfenster-RX erkannt, aber RX-Capture ist nicht verfügbar.")
            return False

        for p in (self.parrot_raw_file,self.parrot_temp_file):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass

        pre=self._parrot_prebuffer_snapshot()
        try:
            self.parrot_raw_handle=open(self.parrot_raw_file,"wb")
            if pre:
                self.parrot_raw_handle.write(pre)
                self.parrot_raw_handle.flush()
        except Exception as e:
            self.parrot_raw_handle=None
            self.log(f"Papagei: Schutzfenster-Puffer konnte nicht geöffnet werden: {e}")
            return False

        self.parrot_guard_buffering=True
        self.parrot_guard_prebuffer_bytes=len(pre)
        self.return_guard_candidate=True
        self.return_guard_rx_started=now
        self.rx_was_active=True
        self.rx_active_since=now
        self.ts_commander_wanted=False
        self.rx_status.setText("● PAPAGEI PRÜFT RÜCKLAUF")
        self._set_big_rx_status(False,blocked=True)

        delta=(now-(self.return_guard_tx_ended or now))*1000
        self.log(
            f"Papagei: RX innerhalb Selbstrücklauf-Schutz (+{delta:.0f} ms) – "
            f"wird vorsorglich gepuffert ({len(pre)/96:.0f} ms Vorlauf)."
        )
        return True

    def _parrot_discard_guard_candidate(self):
        self.parrot_guard_buffering=False
        with self.parrot_capture_lock:
            try:
                if self.parrot_raw_handle:
                    self.parrot_raw_handle.flush()
                    self.parrot_raw_handle.close()
            except Exception:
                pass
            self.parrot_raw_handle=None
        try:
            if self.parrot_raw_file.exists():
                self.parrot_raw_file.unlink()
        except Exception:
            pass
        self.parrot_guard_prebuffer_bytes=0

    def _parrot_promote_guard_candidate(self,now):
        """Turn a long return-guard candidate into a normal Papagei recording."""
        if not self.return_guard_candidate or not self.parrot_guard_buffering:
            return False

        started=self.return_guard_rx_started or now
        duration_ms=(now-started)*1000
        if duration_ms < self.return_real_passage_ms.value():
            return False

        # The already buffered candidate file becomes the live Papagei recording.
        self.return_guard_candidate=False
        self.return_guard_rx_started=None
        self.return_guard_muted=False
        self._refresh_rx_forward_mute()

        self.parrot_guard_buffering=False
        self.parrot_recording=True
        self.parrot_cycle_active=True
        self.parrot_rx_started=started
        self.roger_pending_token += 1

        self.rx_was_active=True
        self.rx_active_since=started
        self.rx_status.setText("● PAPAGEI NIMMT AUF")
        self._set_big_rx_status(True)
        self.ts_commander_wanted=False

        buffered_bytes=0
        try:
            if self.parrot_raw_file.exists():
                buffered_bytes=self.parrot_raw_file.stat().st_size
        except Exception:
            pass

        self.log(
            f"Papagei: Schutzfenster-RX ist echter Funkdurchgang "
            f"({duration_ms:.0f} ms) – Puffer wird zur Aufnahme übernommen "
            f"({buffered_bytes} Byte, Anfang bleibt erhalten)."
        )
        return True

    def _abort_parrot_recording_for_dtmf_ack(self):
        """Drop any stale Papagei capture so a mode acknowledgement has priority."""
        if not (self.parrot_recording or self.parrot_guard_buffering):
            with self.parrot_capture_lock:
                self.parrot_prebuffer.clear()
            return

        self.parrot_recording=False
        self.parrot_guard_buffering=False
        self.parrot_cycle_active=False
        self.parrot_rx_started=None
        self.return_guard_candidate=False
        self.return_guard_rx_started=None

        with self.parrot_capture_lock:
            try:
                if self.parrot_raw_handle:
                    self.parrot_raw_handle.flush()
                    self.parrot_raw_handle.close()
            except Exception:
                pass
            self.parrot_raw_handle=None
            self.parrot_prebuffer.clear()

        for p in (self.parrot_raw_file,self.parrot_temp_file):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass

        self.log("Papagei: laufende/stale Aufnahme für DTMF-Vollzugsmeldung verworfen.")

    def _parrot_start_recording(self):
        if self.parrot_recording or self.parrot_playing or self.parrot_beacon_in_progress:
            return

        if not self._ensure_parrot_capture():
            self.log("Papagei: Aufnahme abgebrochen – RX-Vorlaufpuffer nicht verfügbar.")
            return

        try:
            if self.parrot_raw_file.exists():
                self.parrot_raw_file.unlink()
        except Exception:
            pass
        try:
            if self.parrot_temp_file.exists():
                self.parrot_temp_file.unlink()
        except Exception:
            pass

        pre=self._parrot_prebuffer_snapshot()

        try:
            self.parrot_raw_handle=open(self.parrot_raw_file,"wb")
            if pre:
                self.parrot_raw_handle.write(pre)
                self.parrot_raw_handle.flush()
        except Exception as e:
            self.parrot_raw_handle=None
            self.log(f"Papagei: Aufnahme konnte nicht gestartet werden: {e}")
            return

        self.parrot_recording=True
        self.parrot_cycle_active=True
        # Alle eventuell noch geplanten normalen Rogerbeeps ungültig machen.
        self.roger_pending_token += 1
        self.parrot_rx_started=time.monotonic()
        self.log(
            f"Papagei: RX begonnen – Aufnahme gestartet "
            f"(Vorlaufpuffer {len(pre)/96:.0f} ms / {len(pre)} Byte)."
        )

    def _parrot_stop_recording(self,reason="Funkende"):
        if not self.parrot_recording:
            return

        self.parrot_recording=False
        dur=(time.monotonic()-(self.parrot_rx_started or time.monotonic()))
        self.parrot_rx_started=None

        # Der kontinuierliche parec-Prozess bleibt für den nächsten Vorlaufpuffer
        # aktiv. Nur die aktuelle Durchgangsdatei wird geschlossen.
        with self.parrot_capture_lock:
            try:
                if self.parrot_raw_handle:
                    self.parrot_raw_handle.flush()
                    self.parrot_raw_handle.close()
            except Exception:
                pass
            self.parrot_raw_handle=None

        self.log(f"Papagei: Aufnahme beendet ({reason}) – erkannte RX-Dauer {dur:.1f} s.")

        try:
            raw=self.parrot_raw_file.read_bytes() if self.parrot_raw_file.exists() else b""
            if len(raw) < 9600:
                self.parrot_cycle_active=False
                self.log(f"Papagei: Aufnahme zu kurz/leer ({len(raw)} Byte) – keine Rücksendung.")
                return
            with wave.open(str(self.parrot_temp_file),"wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(48000)
                wf.writeframes(raw)
            self.log(
                f"Papagei: WAV bereit – {len(raw)} Byte Audiodaten "
                f"(inkl. bis zu {self.parrot_rx_prebuffer_ms.value()} ms RX-Vorlauf)."
            )
        except Exception as e:
            self.parrot_cycle_active=False
            self.log(f"Papagei: WAV-Erstellung fehlgeschlagen: {e}")
            return
        finally:
            try:
                if self.parrot_raw_file.exists():
                    self.parrot_raw_file.unlink()
            except Exception:
                pass

        QTimer.singleShot(self.parrot_delay_ms.value(),self._parrot_playback)

    def _parrot_playback(self):
        if not self.parrot_enabled.isChecked():
            self.parrot_cycle_active=False
            return
        if self.rx_was_active or self.tx or self.outgoing_audio_active or self.protection_announcement_busy:
            QTimer.singleShot(250,self._parrot_playback)
            return
        if not self.parrot_temp_file.exists():
            self.parrot_cycle_active=False
            self.log("Papagei: Wiedergabe abgebrochen – WAV-Datei fehlt.")
            return

        self.parrot_playing=True
        self.parrot_cycle_active=True
        if hasattr(self,"parrot_channel_commander") and self.parrot_channel_commander.isChecked():
            self._set_parrot_channel_commander(True,"Funk-Papagei")
        self.roger_pending_token += 1
        self.active_tx_kind="parrot"
        with self.parrot_capture_lock:
            self.parrot_prebuffer.clear()

        try:
            self.set_ptt(True)
            lead=self.parrot_lead_ms.value()
            self.log(f"Papagei: PTT EIN – Vorlauf {lead} ms vor Wiedergabe.")
        except Exception as e:
            self.parrot_playing=False
            self.parrot_cycle_active=False
            self.log(f"Papagei: PTT konnte nicht eingeschaltet werden: {e}")
            return

        def finish_cycle():
            # PTT bleibt bis nach optionalem Rogerbeep und Nachlauf eingeschaltet.
            def release_ptt():
                try:
                    if self.tx:
                        self.set_ptt(False)
                except Exception as e:
                    self.log(f"Papagei: PTT AUS fehlgeschlagen: {e}")
                self.parrot_playing=False
                self.parrot_cycle_active=False
                if hasattr(self,"parrot_channel_commander") and self.parrot_channel_commander.isChecked():
                    self._set_parrot_channel_commander(False,"Funk-Papagei")
                self.log("Papagei: bereit.")

            QTimer.singleShot(max(100,self.hang.value()),release_ptt)

        def play_inline_roger():
            if not self.parrot_roger.isChecked():
                finish_cycle()
                return
            try:
                sink=self.target_sink.currentData()
                if not sink:
                    self.log("Papagei: Rogerbeep übersprungen – kein Funkgeräte-Ausgang gewählt.")
                    finish_cycle()
                    return
                path=self._prepare_roger_file()
                volume=max(1,min(100,self.roger_volume.value()))
                pa_volume=int(65536*volume/100)
                self.roger_busy=True
                proc_r=subprocess.Popen(
                    ["paplay",get_audio_latency().pacat_argument(),f"--device={sink}",f"--volume={pa_volume}",str(path)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                self.log(f"Papagei: Rogerbeep in gleicher PTT gestartet: {self.roger_type.currentText()}")
            except Exception as e:
                self.roger_busy=False
                self.log(f"Papagei: Rogerbeep fehlgeschlagen: {e}")
                finish_cycle()
                return

            def poll_roger():
                if proc_r.poll() is None:
                    QTimer.singleShot(50,poll_roger)
                    return
                self.roger_busy=False
                self.last_roger_time=time.monotonic()
                self.rx_ignore_until=self.last_roger_time+(self.rx_ignore_after_roger.value()/1000.0)
                self.log("Papagei: Rogerbeep in gleicher PTT beendet.")
                finish_cycle()
            QTimer.singleShot(50,poll_roger)

        def start_audio():
            if not self.parrot_enabled.isChecked():
                self.parrot_playing=False
                self.parrot_cycle_active=False
                try: self.set_ptt(False)
                except Exception: pass
                return
            try:
                proc=self.play_to_virtual(self.parrot_temp_file,"parrot")
                self.log("Papagei: Wiedergabe gestartet.")
            except Exception as e:
                self.parrot_playing=False
                self.parrot_cycle_active=False
                self.log(f"Papagei: Wiedergabe fehlgeschlagen: {e}")
                try: self.set_ptt(False)
                except Exception: pass
                return

            def done():
                if proc.poll() is None:
                    QTimer.singleShot(100,done)
                    return
                self.log(f"Papagei: Wiedergabe beendet (paplay Exit-Code {proc.returncode}).")
                play_inline_roger()
            QTimer.singleShot(100,done)

        QTimer.singleShot(self.parrot_lead_ms.value(),start_audio)

    def _queue_parrot_beacon(self):
        if not self._is_radio_parrot_mode():
            self.parrot_pending_beacon=False
            self.parrot_beacon_free_since=None
            return
        if not self.parrot_pending_beacon:
            self.parrot_pending_beacon=True
            self.parrot_beacon_free_since=None
            self.log("Papageibake fällig – wartet auf freien Funkkanal.")
    def _parrot_send_beacon(self):
        if not self._is_radio_parrot_mode():
            self.parrot_pending_beacon=False
            self.parrot_beacon_free_since=None
            return
        if not self.parrot_enabled.isChecked() or not self.parrot_beacon_enabled.isChecked():
            self.parrot_pending_beacon=False
            return
        p=self.parrot_beacon_file.text().strip()
        if not p:
            self.parrot_pending_beacon=False
            self.parrot_beacon_free_since=None
            self.parrot_beacon_retry_after=time.monotonic()+60.0
            self.log("Papageibake fällig, aber keine WAV-Datei gewählt – neuer Versuch frühestens in 60 s.")
            return
        if not Path(p).is_file():
            self.parrot_pending_beacon=False
            self.parrot_beacon_free_since=None
            self.parrot_beacon_retry_after=time.monotonic()+60.0
            self.log(f"Papageibake fehlt: {p} – neuer Versuch frühestens in 60 s.")
            return
        if self._parrot_channel_busy():
            self._queue_parrot_beacon()
            return

        protection_token=self._begin_rf_exclusive("Papageibake")
        self.parrot_beacon_in_progress=True
        self.parrot_pending_beacon=False
        self.parrot_beacon_free_since=None
        self.roger_pending_token += 1
        self.active_tx_kind="beacon"
        with self.parrot_capture_lock:
            self.parrot_prebuffer.clear()

        try:
            self.set_ptt(True)
            lead=self.parrot_beacon_lead_ms.value()
            self.log(f"Papageibake: PTT EIN – Vorlauf {lead} ms.")
        except Exception as e:
            self.parrot_beacon_in_progress=False
            self._end_rf_exclusive(protection_token)
            self.log(f"Papageibake: PTT konnte nicht eingeschaltet werden: {e}")
            return

        def start_beacon_audio():
            if not self.parrot_enabled.isChecked():
                self.parrot_beacon_in_progress=False
                try: self.set_ptt(False)
                except Exception: pass
                self._end_rf_exclusive(protection_token)
                return
            try:
                proc=self.play_to_virtual(p,"beacon")
                self.parrot_beacon_proc=proc
                self.log(f"Papageibake gestartet: {Path(p).name}")
            except Exception as e:
                self.parrot_beacon_in_progress=False
                self.parrot_beacon_proc=None
                self.parrot_beacon_retry_after=time.monotonic()+60.0
                self.log(f"Papageibake fehlgeschlagen: {e} – neuer Versuch frühestens in 60 s.")
                try: self.set_ptt(False)
                except Exception: pass
                self._end_rf_exclusive(protection_token)
                return

            def poll():
                if proc.poll() is None:
                    QTimer.singleShot(100,poll)
                    return
                self.parrot_beacon_proc=None
                self.log("Papageibake Audio beendet – PTT-Nachlauf läuft.")

                def finish():
                    try:
                        if self.tx:
                            self.set_ptt(False)
                    except Exception as e:
                        self.log(f"Papageibake: PTT AUS fehlgeschlagen: {e}")
                    self.parrot_beacon_in_progress=False
                    self.parrot_last_beacon=time.monotonic()
                    self._end_rf_exclusive(protection_token)
                    self.log(f"Papageibake beendet – Intervall neu gestartet: {self.parrot_beacon_interval.value()} Minuten.")
                tail=max(0,self.parrot_beacon_tail_ms.value())
                self.log(f"Papageibake: Audio vollständig beendet – PTT-Nachlauf {tail} ms.")
                QTimer.singleShot(tail,finish)

            QTimer.singleShot(100,poll)

        QTimer.singleShot(self.parrot_beacon_lead_ms.value(),start_beacon_audio)

    def _parrot_tick(self,now):
        # Funk-Papagei und Papageibake dürfen ausschließlich in der eigenen
        # Betriebsart laufen. Gespeicherte Altwerte sind damit wirkungslos.
        if not self._is_radio_parrot_mode():
            return
        if not hasattr(self,"parrot_enabled") or not self.parrot_enabled.isChecked():
            return

        # Capture-Wächter: Stirbt parec während einer laufenden Aufnahme,
        # wird der Durchgang verworfen statt als scheinbar vollständige WAV
        # zurückgesendet. Neustart erfolgt erst im freien Zustand.
        capture_dead = bool(
            self.parrot_capture_proc is not None
            and self.parrot_capture_proc.poll() is not None
        )
        if capture_dead:
            rc=self.parrot_capture_proc.returncode
            self.parrot_capture_proc=None
            if self.parrot_recording or self.parrot_guard_buffering:
                was_guard_candidate=self.parrot_guard_buffering and not self.parrot_recording
                self.parrot_recording=False
                self.parrot_guard_buffering=False
                self.parrot_cycle_active=False
                self.parrot_rx_started=None
                self.return_guard_candidate=False
                self.return_guard_rx_started=None
                with self.parrot_capture_lock:
                    try:
                        if self.parrot_raw_handle:
                            self.parrot_raw_handle.close()
                    except Exception:
                        pass
                    self.parrot_raw_handle=None
                try:
                    if self.parrot_raw_file.exists():
                        self.parrot_raw_file.unlink()
                except Exception:
                    pass
                if was_guard_candidate:
                    self.log(f"Papagei: RX-Capture während Schutzfenster-Pufferung ausgefallen (Exit-Code {rc}) – Kandidat verworfen.")
                else:
                    self.log(f"Papagei: RX-Capture während Aufnahme ausgefallen (Exit-Code {rc}) – Durchgang verworfen.")
            elif not self.parrot_playing and not self.parrot_beacon_in_progress:
                self.log(f"Papagei: RX-Vorlaufpuffer beendet (Exit-Code {rc}) – Neustart wird versucht.")
            self.parrot_capture_fault_logged=True

        if (self.parrot_capture_proc is None
                and not self.parrot_recording
                and not self.parrot_playing
                and not self.parrot_beacon_in_progress):
            if self._ensure_parrot_capture():
                self.parrot_capture_fault_logged=False
        if self.return_guard_candidate and self.parrot_guard_buffering and self.return_guard_rx_started is not None:
            self._parrot_promote_guard_candidate(now)

        if self.parrot_recording and self.parrot_rx_started is not None:
            if now-self.parrot_rx_started >= self.parrot_max_seconds.value():
                self._parrot_stop_recording("maximale Aufnahmedauer erreicht")
        if (self.parrot_beacon_enabled.isChecked()
                and not self.parrot_pending_beacon
                and not self.parrot_beacon_in_progress
                and now >= getattr(self,"parrot_beacon_retry_after",0.0)):
            if now-self.parrot_last_beacon >= self.parrot_beacon_interval.value()*60:
                self._queue_parrot_beacon()
        if self.parrot_pending_beacon and not self.parrot_beacon_in_progress:
            if self._parrot_channel_busy():
                self.parrot_beacon_free_since=None
            else:
                if self.parrot_beacon_free_since is None:
                    self.parrot_beacon_free_since=now
                    self.log(f"Papageibake: Kanal frei – Freiwartezeit {self.parrot_beacon_free_wait_ms.value()} ms läuft.")
                elif (now-self.parrot_beacon_free_since)*1000 >= self.parrot_beacon_free_wait_ms.value():
                    self._parrot_send_beacon()

    def on_rx_activity(self,active):
        now=time.monotonic()

        # FRN 0.6.2: Funk-RX/VOX steuert FRN-TX in beiden Funkmodi.
        if self._mode() in ("gateway","radio_parrot"):
            panel=getattr(self,"frn_panel",None)
            if panel is not None and panel.connected and panel.audio_enabled.isChecked():
                panel.ptt(bool(active),force=True)

        if hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked():
            # *91# may enable Papagei while the same RF carrier is still up.
            # IMPORTANT: this release gate must run before the pending-ACK gate.
            # Otherwise the control carrier would remain marked active forever
            # and "Papagei EIN" could never be transmitted.
            if getattr(self,"dtmf_parrot_wait_rx_free",False):
                if active:
                    self.rx_was_active=True
                    self.rx_active_since=now
                    self.ts_commander_wanted=False
                    self.rx_status.setText("● PAPAGEI WARTET AUF FUNKENDE")
                    self._set_big_rx_status(False,blocked=True)
                    return

                self.dtmf_parrot_wait_rx_free=False
                self.dtmf_control_rx_active=False
                self.rx_was_active=False
                self.rx_active_since=None
                self.ts_commander_wanted=False
                with self.parrot_capture_lock:
                    self.parrot_prebuffer.clear()
                self.rx_status.setText("● PAPAGEI WARTET AUF BESTÄTIGUNG" if getattr(self,"dtmf_mode_ack_pending",False) else "● PAPAGEI WARTET")
                self._set_big_rx_status(False)
                self.log("Papagei: DTMF-Steuerdurchgang beendet – Kanal für Vollzugsmeldung frei.")
                return

            # A pending mode confirmation has priority.  Do not start a new
            # Papagei recording before "Papagei aktiv" has actually gone out.
            if getattr(self,"dtmf_mode_ack_pending",False):
                if active:
                    self.rx_was_active=True
                    self.rx_active_since=now
                    self.ts_commander_wanted=False
                    self.rx_status.setText("● PAPAGEI WARTET AUF BESTÄTIGUNG")
                    self._set_big_rx_status(False,blocked=True)
                else:
                    self.rx_was_active=False
                    self.rx_active_since=None
                    self.ts_commander_wanted=False
                    if not getattr(self,"dtmf_session_active",False):
                        self.dtmf_control_rx_active=False
                    self.rx_status.setText("● PAPAGEI WARTET AUF BESTÄTIGUNG")
                    self._set_big_rx_status(False)
                return

            # Internal acknowledgement audio must never become Papagei input.
            if self.outgoing_audio_active:
                return

            # Eigene Papagei-/Roger-Aussendungen dürfen nach PTT AUS nicht sofort
            # als neuer Papagei-Durchgang gelten. Anders als zuvor wird ein RX
            # im Schutzfenster aber gepuffert, damit ein echter Funkdurchgang
            # später vollständig übernommen werden kann.
            if active and self.return_guard_muted and not self.return_guard_candidate:
                if now <= self.return_guard_until:
                    if self._parrot_begin_guard_candidate(now):
                        return
                    # Wenn die Pufferung ausnahmsweise nicht möglich ist,
                    # bleibt die alte Schutzwirkung erhalten.
                    self.return_guard_candidate=True
                    self.return_guard_rx_started=now
                    self.rx_was_active=True
                    self.ts_commander_wanted=False
                    self.log("Papagei: RX im Schutzfenster – Pufferung fehlgeschlagen, Durchgang wird nur vermessen.")
                    return
                self.return_guard_muted=False
                self._refresh_rx_forward_mute()

            if active and self.return_guard_candidate:
                self.rx_was_active=True
                self.ts_commander_wanted=False
                # Bei einem langen Kandidaten wird normalerweise bereits der
                # Timer hochstufen. Diese Prüfung macht das Verhalten auch bei
                # weiteren RX-Events deterministisch.
                self._parrot_promote_guard_candidate(now)
                return

            if (not active) and self.return_guard_candidate:
                started=self.return_guard_rx_started or now
                duration=(now-started)*1000
                buffered=self.parrot_guard_buffering
                self.return_guard_candidate=False
                self.return_guard_rx_started=None
                self.return_guard_muted=False
                self._refresh_rx_forward_mute()
                self.rx_was_active=False
                self.rx_active_since=None
                self.ts_commander_wanted=False
                self.rx_status.setText("● PAPAGEI WARTET")
                self._set_big_rx_status(False)

                if buffered:
                    self._parrot_discard_guard_candidate()

                if duration <= self.return_max_tail_ms.value():
                    self.log(f"Papagei: kurzer Schutzfenster-RX beendet ({duration:.0f} ms) – als Selbstrücklauf verworfen.")
                    self._register_return_event(duration)
                elif duration >= self.return_real_passage_ms.value():
                    # Dieser Fall sollte nur auftreten, falls der Tick während
                    # des Durchgangs nicht rechtzeitig zur Hochstufung kam.
                    self.log(
                        f"Papagei: echter Funkdurchgang im Schutzfenster endete nach {duration:.0f} ms, "
                        f"konnte aber nicht mehr hochgestuft werden."
                    )
                else:
                    self.log(f"Papagei: RX im Schutzfenster beendet ({duration:.0f} ms) – Übergangsbereich, verworfen.")
                return

            # Im Papageibetrieb übernimmt der Papagei die RX-Verarbeitung komplett.
            # Dadurch wird der normale RX-Rogerbeep nicht zusätzlich ausgelöst.
            if self.parrot_playing or self.parrot_beacon_in_progress:
                return

            if active:
                self.rx_was_active=True
                self.rx_active_since=now
                self.rx_status.setText("● PAPAGEI NIMMT AUF")
                self._set_big_rx_status(True)
                self.ts_commander_wanted=False
                if not self.parrot_recording:
                    self._parrot_start_recording()
                return

            self.rx_was_active=False
            self.rx_active_since=None
            self.rx_status.setText("● PAPAGEI WARTET")
            self._set_big_rx_status(False)
            self.ts_commander_wanted=False
            if self.parrot_recording:
                self._parrot_stop_recording("Funkende")
            return

        # A DTMF control carrier is not a normal voice QSO.  When the
        # carrier drops after *...#, release the channel explicitly and do not
        # schedule the normal Rogerbeep.  The Vollzugsmeldung is already the
        # acknowledgement for this control transmission.
        if (not active) and getattr(self,"dtmf_control_rx_active",False):
            self.dtmf_control_rx_active=False
            self.rx_was_active=False
            self.rx_active_since=None
            self.ts_commander_wanted=False
            self.roger_pending_token += 1
            self.rx_status.setText("● FUNK RX FREI")
            self._set_big_rx_status(False)
            self.log("DTMF-Steuerdurchgang beendet – kein normaler Rogerbeep; Kanal für Vollzugsmeldung frei.")
            return

        # Selbstrücklauf: Nur RX, das innerhalb des Schutzfensters BEGINNT,
        # wird blockiert. Später beginnende Funkdurchgänge bleiben unangetastet.
        if active and self.return_guard_muted and not self.return_guard_candidate:
            if now <= self.return_guard_until:
                self.return_guard_candidate=True
                self.return_guard_rx_started=now
                self._refresh_rx_forward_mute()
                self.rx_was_active=True
                self.rx_status.setText("● FUNK RX / RÜCKLAUFSCHUTZ")
                self._set_big_rx_status(False,blocked=True)
                self.ts_commander_wanted=False
                delta=(now-(self.return_guard_tx_ended or now))*1000
                self.log(f"RX innerhalb Selbstrücklauf-Schutz begonnen (+{delta:.0f} ms) – kompletter Durchgang wird vermessen.")
                return
            else:
                self.return_guard_muted=False
                self._refresh_rx_forward_mute()

        if active and self.return_guard_candidate:
            # Folgemeldungen während desselben blockierten RX-Durchgangs.
            self.rx_was_active=True
            self.ts_commander_wanted=False
            return

        if (not active) and self.return_guard_candidate:
            started=self.return_guard_rx_started or now
            duration=(now-started)*1000
            self.return_guard_candidate=False
            self.return_guard_rx_started=None
            self.return_guard_muted=False
            self._refresh_rx_forward_mute()
            self.rx_was_active=False
            self.rx_active_since=None
            self.ts_commander_wanted=False
            self.rx_status.setText("● FUNK RX FREI")
            self._set_big_rx_status(False)
            if duration <= self.return_max_tail_ms.value():
                self._register_return_event(duration)
            elif duration >= self.return_real_passage_ms.value():
                self.log(f"Echter Funkdurchgang während Selbstrücklauf-Schutz erkannt: {duration:.0f} ms – nicht zu VoIP übertragen.")
                QTimer.singleShot(self.return_repeat_wait_ms.value(),self._announce_lost_passage)
            else:
                self.log(f"RX während Selbstrücklauf-Schutz beendet: {duration:.0f} ms – Übergangsbereich, nicht als Rücklauf gezählt.")
            return

        if self.roger_busy or now < self.rx_ignore_until:
            if hasattr(self,"diagnostic_mode") and self.diagnostic_mode.isChecked():
                self.log("RX-Ereignis während Rogerbeep/Sperrzeit ignoriert.")
            self.rx_was_active=False
            self.rx_active_since=None
            self.rx_status.setText("● FUNK RX SPERRZEIT")
            self._set_big_rx_status(False,blocked=True)
            self.ts_commander_wanted=False
            return
        if active:
            self.protection_rx_free_since=None
            self.roger_pending_token += 1
            self.rx_was_active=True
            if self.rx_active_since is None: self.rx_active_since=now
            self.rx_status.setText("● FUNK RX / SIGNAL")
            self._set_big_rx_status(True)
            self.ts_commander_wanted=True
            if self.diagnostic_mode.isChecked(): self.log("RX erkannt: gültiger Funkdurchgang aktiv.")
            return

        self.rx_status.setText("● FUNK RX FREI")
        self.ts_commander_wanted=False
        self.rx_active_since=None
        # In Dauer-RX safe mode a single "frei" event no longer unlocks the
        # protection. _protection_tick() requires a continuous stable free time.
        if self.protection_waiting_for_rx_free and self.protection_muted and self.protection_reason in ("Dauer-RX","Selbstrücklauf"):
            self.protection_rx_free_since=now
        self._set_big_rx_status(False)
        if not self.rx_was_active:
            return
        self.rx_was_active=False
        if self.diagnostic_mode.isChecked(): self.log("RX beendet: Kanal ist frei.")
        if self.roger_type.currentText() == "Aus":
            return
        self.roger_pending_token += 1
        token=self.roger_pending_token
        delay=self.roger_min_free.value()+self.roger_delay.value()
        if self.diagnostic_mode.isChecked():
            self.log(f"Rogerbeep geplant nach {delay} ms (Frei-Zeit + Verzögerung).")
        QTimer.singleShot(delay, lambda t=token:self._roger_after_delay(t))

    def _roger_after_delay(self,token):
        if hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked():
            if self.diagnostic_mode.isChecked():
                self.log("Rogerbeep verworfen: Papageibetrieb aktiv.")
            return
        if token != self.roger_pending_token or self.rx_was_active:
            if self.diagnostic_mode.isChecked(): self.log("Rogerbeep verworfen: neues RX-Signal erkannt.")
            return
        now=time.monotonic()
        cooldown=self.roger_cooldown.value()/1000.0
        if cooldown > 0 and self.last_roger_time and now-self.last_roger_time < cooldown:
            if self.diagnostic_mode.isChecked(): self.log("Rogerbeep verworfen: Cooldown noch aktiv.")
            return
        if self.tx or self.roger_busy or not self.bridge or not self.ptt:
            self.log("Rogerbeep übersprungen: Sender/Gateway ist gerade nicht frei.")
            return
        self.send_roger_beep()

    def _prepare_roger_file(self):
        kind=self.roger_type.currentText()
        if kind == "CW K (-.-)":
            make_cw("K",ROGER_FILE,self.roger_wpm.value(),self.roger_freq.value())
            return ROGER_FILE
        if kind == "Kurzer Einzelton":
            make_roger_tone(ROGER_FILE,"single",self.roger_freq.value())
            return ROGER_FILE
        if kind == "Doppelton":
            make_roger_tone(ROGER_FILE,"double",self.roger_freq.value())
            return ROGER_FILE
        if kind == "Eigene WAV-Datei":
            p=Path(self.roger_wav.text().strip())
            if not p.exists():
                raise RuntimeError("Bitte zuerst eine gültige Rogerbeep-WAV auswählen.")
            return p
        raise RuntimeError("Rogerbeep ist ausgeschaltet.")

    def send_roger_beep(self):
        if self.roger_busy:
            return
        sink=self.target_sink.currentData()
        if not sink:
            self.log("Rogerbeep nicht gesendet: kein Funkgeräte-Ausgang gewählt.")
            return
        try:
            path=self._prepare_roger_file()
            self.roger_busy=True
            self.rx_was_active=False
            self.active_tx_kind="roger"
            self.set_ptt(True)
            volume=max(1,min(100,self.roger_volume.value()))
            pa_volume=int(65536*volume/100)
            self.roger_proc=subprocess.Popen([
                "paplay",get_audio_latency().pacat_argument(),f"--device={sink}",f"--volume={pa_volume}",str(path)
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.log(f"Rogerbeep über HF gestartet: {self.roger_type.currentText()}")
            QTimer.singleShot(50,self._poll_roger)
        except Exception as e:
            self.roger_busy=False
            if self.ptt and not self.outgoing_audio_active:
                self.set_ptt(False)
            self.log(f"Rogerbeep-Fehler: {e}")
            self.show_copyable_error("Rogerbeep",str(e))

    def _poll_roger(self):
        if not self.roger_busy:
            return
        if self.roger_proc and self.roger_proc.poll() is None:
            QTimer.singleShot(50,self._poll_roger)
            return
        QTimer.singleShot(120,self._finish_roger)

    def _finish_roger(self):
        if not self.roger_busy:
            return
        self.roger_busy=False
        self.roger_proc=None
        self.last_roger_time=time.monotonic()
        self.rx_ignore_until=self.last_roger_time+(self.rx_ignore_after_roger.value()/1000.0)
        self.rx_was_active=False
        if not self.outgoing_audio_active:
            self.set_ptt(False)
        self.log("Rogerbeep über HF beendet.")

    def test_roger_beep(self):
        if self.roger_type.currentText() == "Aus":
            QMessageBox.information(self,"Rogerbeep","Bitte zuerst einen Rogerbeep-Typ auswählen.")
            return
        try:
            if not self.ptt:
                self.create_ptt()
            self.send_roger_beep()
        except Exception as e:
            self.show_copyable_error("Rogerbeep-Test",str(e))

    def _on_rx_detector_error(self,error):
        text=str(error)
        if getattr(self,"_rx_rearm_in_progress",False) and ("broken pipe" in text.lower() or "errno 32" in text.lower()):
            self.log("RX-Erkennung: erwarteter Pipe-Abbruch beim kontrollierten Neuarmieren ignoriert.")
            return
        self.log(f"RX-Erkennungsfehler: {text}")

    def start_gateway(self):

        if getattr(self, "_restore_transmission_blocked", False):
            return

        self._invalidate_voip_roger_routes()
        self.ensure_gateway_sink()
        if hasattr(self, "auto_route") and self.auto_route.isChecked():
            self.auto_route_known_apps()
        try:
            make_virtual_sink(); self.create_ptt(); sink=self.target_sink.currentData()
            if not sink: raise RuntimeError("Bitte zuerst den Ausgang zum Funkgerät auswählen.")
            if self.bridge: self.bridge.stop()
            self.bridge=AudioBridge(sink,self.threshold.value(),self.hang.value(),self.tx_gain.value())
            self.bridge.set_output_muted(self.protection_muted)
            self.bridge.signals.level.connect(self.meter.setValue)
            self.bridge.signals.db_level.connect(lambda db:self.tx_db_label.setText(f"TX Eingang: {db:.1f} dBFS"))
            self.bridge.signals.clipping.connect(self.on_tx_clipping)
            self._failed_audio_bridge = None
            self.bridge.signals.activity.connect(
                self._on_bridge_audio_activity
            )
            self.bridge.signals.error.connect(
                self._on_bridge_audio_error
            )
            self.bridge.start()

            if self.rx_detector: self.rx_detector.stop()
            self.rx_detector=None
            rx_source=self.rx_source.currentData() if hasattr(self,"rx_source") else None
            if rx_source:
                if (hasattr(self,"rx_hw_port_enable") and self.rx_hw_port_enable.isChecked()
                        and hasattr(self,"rx_hw_port_restore") and self.rx_hw_port_restore.isChecked()):
                    self._apply_rx_hardware_port(log_result=False)
                make_rx_source()
                self.rx_detector=RxActivityDetector(
                    rx_source,self.rx_threshold.value(),self.rx_hang.value(),
                    self.rx_gain.value(),self.rx_hysteresis.value(),self.rx_min_signal.value()
                )
                self.rx_detector.signals.level.connect(self.rx_meter.setValue)
                self.rx_detector.signals.db_level.connect(self.on_rx_db_level)
                self.rx_detector.signals.activity.connect(self.on_rx_activity)
                self.rx_detector.signals.dtmf.connect(self._on_dtmf_digit)
                self.rx_detector.signals.error.connect(self._on_rx_detector_error)
                self._apply_dtmf_detector_settings()
                self.rx_detector.start()
                self._refresh_rx_forward_mute()
                self.log(f"Funk-RX aktiv: {rx_source} -> FunkGateway_RX_Input, RX-Gain: {self.rx_gain.value()} dB")
                if hasattr(self,"parrot_enabled") and self.parrot_enabled.isChecked():
                    self._ensure_parrot_capture()
            # The RX virtual microphone now exists; enforce both VoIP directions
            # for the ACTUAL operating mode.  In Funk-Papagei this deliberately
            # keeps VoIP away from FunkGateway_TX and the RF isolation below
            # mutes supported platform playback completely.
            active_mode=self._mode()
            self._route_voip_clients_for_mode(active_mode)
            if active_mode=="radio_parrot":
                self._set_tx_forward_muted(False)
                self._sync_parrot_voip_playback_mute()
                self._ensure_parrot_capture()
            self.save_cfg()
            if hasattr(self,"auto_route") and self.auto_route.isChecked():
                self.auto_route_known_apps()
            self._set_tx_forward_muted(False)
            self.log(f"Gateway gestartet. Audio-Automatik und Routing-Wächter aktiv. TX-Gain: {self.tx_gain.value()} dB")
        except Exception as e: self.show_copyable_error("Start fehlgeschlagen",str(e))

    def stop_gateway(self,preserve_dtmf=False):
        self._invalidate_voip_roger_routes()
        self._cancel_voip_tx_session("Gateway gestoppt")
        self._sync_native_mumble_radio_tx(False)
        self._stop_parrot_capture()
        self.ts_commander_wanted=False
        self._set_big_rx_status(False)
        if self.rx_detector: self.rx_detector.stop(); self.rx_detector=None
        if self.bridge: self.bridge.stop(); self.bridge=None
        if self.roger_proc:
            try: self.roger_proc.terminate()
            except Exception: pass
            self.roger_proc=None
        self.roger_busy=False; self.outgoing_audio_active=False
        if not preserve_dtmf:
            self.dtmf_session_active=False; self.dtmf_session_muted=False; self.dtmf_buffer=""
            self.dtmf_control_rx_active=False
            self.dtmf_ack_waiting_labels.clear()
            self.dtmf_mode_ack_generation += 1
            self.dtmf_mode_ack_pending=False
        if self.ptt: self.set_ptt(False)
        panel=getattr(self,"frn_panel",None)
        if panel is not None and panel.connected:
            panel.ptt(False,force=True)
        self._shutdown_ptt()
        self.log("Gateway gestoppt.")

    def emergency(self):
        self._invalidate_voip_roger_routes()
        self._cancel_voip_tx_session("NOT-AUS / TOT")
        self._sync_native_mumble_radio_tx(False)
        self.ts_commander_wanted=False
        self._set_big_rx_status(False)
        if self.rx_detector: self.rx_detector.stop(); self.rx_detector=None
        if self.bridge: self.bridge.stop(); self.bridge=None
        if self.roger_proc:
            try: self.roger_proc.terminate()
            except Exception: pass
            self.roger_proc=None
        self.roger_busy=False; self.outgoing_audio_active=False
        try:
            if self.ptt: self.ptt.key(False)
        except Exception: pass
        self.tx=False; self.tx_since=None; self.tx_lbl.setText("● PTT AUS")
        panel=getattr(self,"frn_panel",None)
        if panel is not None and panel.connected:
            panel.ptt(False,force=True)
        self.log("NOT-AUS ausgelöst: PTT AUS.")

    def test_ptt(self):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        try:
            self.create_ptt(); self.set_ptt(True); QApplication.processEvents(); time.sleep(.7); self.set_ptt(False)
            QMessageBox.information(self,"PTT-Test","PTT-Test abgeschlossen.")
        except Exception as e: self.show_copyable_error("PTT-Test",str(e))

    def update_cos_label(self): self.cos_lbl.setText("● KANAL BELEGT" if self.cos_manual.isChecked() else "● KANAL FREI")
    def choose_id(self):
        p,_=QFileDialog.getOpenFileName(self,"Rufzeichen-WAV wählen","","WAV (*.wav)")
        if p: self.id_file.setText(p); self.save_cfg()
    def play_to_virtual(self,path,kind="manual"):
        if not Path(path).exists(): raise RuntimeError(f"Datei nicht gefunden: {path}")
        make_virtual_sink()
        self.tx_source_hint=kind

        isolated_parrot=bool(
            kind in ("parrot","beacon","dtmf_ack")
            and hasattr(self,"parrot_enabled")
            and self.parrot_enabled.isChecked()
            and hasattr(self,"parrot_mute_voip")
            and self.parrot_mute_voip.isChecked()
        )

        if isolated_parrot:
            sink=self.target_sink.currentData() if hasattr(self,"target_sink") else None
            if not sink:
                raise RuntimeError("Kein Funkgeräte-Ausgang für isolierte Papagei-Wiedergabe gewählt.")
            # IMPORTANT: bypass FunkGateway_TX.monitor entirely.  That monitor
            # contains the mixed application audio, including TeamSpeak.
            proc=subprocess.Popen(["paplay",get_audio_latency().pacat_argument(),f"--device={sink}",str(path)])
            self.log(f"Papagei-Isolation: interne {kind}-WAV direkt zum Funkgeräte-Ausgang gesendet.")
        else:
            proc=subprocess.Popen(["paplay",get_audio_latency().pacat_argument(),"--device=funkgateway_tx",str(path)])
        def clear_hint():
            if proc.poll() is None:
                QTimer.singleShot(100,clear_hint)
                return
            # AudioBridge/Hang darf das aktuelle TX-Ende noch mit der Quelle verknüpfen.
            QTimer.singleShot(max(300,self.hang.value()+150),lambda:self._clear_tx_source_hint(kind))
        QTimer.singleShot(100,clear_hint)
        return proc

    def _clear_tx_source_hint(self,kind):
        if self.tx_source_hint == kind:
            self.tx_source_hint=None

    def record_id(self):
        """Record the callsign announcement from the selected Pulse source."""
        source=self.input_device.currentData()
        if not source:
            QMessageBox.critical(
                self,
                "Aufnahme nicht verfügbar",
                "Bitte zuerst eine gültige Mikrofonquelle auswählen."
            )
            return

        try:
            ensure_cfg()
            seconds=self.id_record_seconds.value()
            rate=48000

            QMessageBox.information(
                self,
                "Aufnahme",
                f"Nach OK beginnt die Aufnahme für {seconds} Sekunden.\\n"
                "Sprich danach deine Rufzeichenansage."
            )
            QApplication.processEvents()

            self.log(
                f"Rufzeichenaufnahme gestartet ({seconds} s) "
                f"von Quelle: {source}"
            )

            proc=subprocess.Popen(
                [
                    "parec",
                    get_audio_latency().parec_argument(),
                    f"--device={source}",
                    "--format=s16le",
                    f"--rate={rate}",
                    "--channels=1",
                    "--file-format=wav",
                    str(ID_RECORDING_FILE),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )

            time.sleep(seconds)
            proc.send_signal(signal.SIGINT)

            try:
                _,err=proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                _,err=proc.communicate(timeout=2)

            if not ID_RECORDING_FILE.exists():
                raise RuntimeError("Es wurde keine WAV-Datei erzeugt.")

            if ID_RECORDING_FILE.stat().st_size < 1000:
                raise RuntimeError("Die Aufnahme ist leer oder unvollständig.")

            with wave.open(str(ID_RECORDING_FILE),"rb") as wf:
                if wf.getsampwidth() != 2:
                    raise RuntimeError(
                        "Die Aufnahme hat ein unerwartetes Audioformat."
                    )
                frames=wf.readframes(wf.getnframes())

            samples=array.array("h")
            samples.frombytes(frames)

            if not samples:
                raise RuntimeError("Die Aufnahme enthält keine Audiodaten.")

            sum_sq=sum(int(s)*int(s) for s in samples)
            rms=(sum_sq/len(samples))**0.5
            dbfs=-120.0 if rms <= 0 else 20.0*math.log10(rms/32768.0)

            self.log(f"Rufzeichenaufnahme Pegel: {dbfs:.1f} dBFS")

            if dbfs < -65.0:
                QMessageBox.warning(
                    self,
                    "Aufnahme sehr leise",
                    "Die WAV-Datei wurde aufgenommen, enthält aber praktisch "
                    "kein hörbares Signal.\\n\\n"
                    f"Gemessener Pegel: {dbfs:.1f} dBFS\\n"
                    "Bitte prüfe die ausgewählte Mikrofonquelle."
                )
                self.log("Warnung: Rufzeichenaufnahme ist praktisch stumm.")
                return

            self.id_file.setText(str(ID_RECORDING_FILE))
            self.log("Rufzeichenaufnahme gespeichert.")

            QMessageBox.information(
                self,
                "Aufnahme fertig",
                f"Die Rufzeichenansage wurde gespeichert.\\n"
                f"Aufnahmepegel: {dbfs:.1f} dBFS"
            )
            self.save_cfg()

        except Exception as e:
            self.show_copyable_error("Aufnahmefehler",str(e))
            self.log(f"Rufzeichenaufnahme fehlgeschlagen: {e}")
    def preview_id(self):
        p=self.id_file.text().strip()
        if not p or not Path(p).exists(): QMessageBox.warning(self,"Rufzeichen","Bitte zuerst eine gültige Rufzeichendatei auswählen oder aufnehmen."); return
        subprocess.Popen(["paplay",get_audio_latency().pacat_argument(),p])

    def _id_channel_busy(self):
        return bool(
            self.tx or self.outgoing_audio_active or self.rx_was_active
            or self.roger_busy or self.protection_announcement_busy
            or self.protection_muted or self.return_guard_muted or self.cos_manual.isChecked()
        )

    def _queue_id(self,reason="Intervall"):
        if not self.pending_id:
            self.pending_id=True
            self.id_channel_free_since=None
            self.log(f"Rufzeichenbake fällig ({reason}) – wartet auf freien Funk-/VoIP-Weg.")

    def send_id(self):
        p=self.id_file.text().strip()
        if not p:
            QMessageBox.warning(self,"Rufzeichen","Bitte zuerst eine WAV-Datei auswählen.")
            return
        if self.id_in_progress:
            return
        if self.id_wait_free.isChecked() and self._id_channel_busy():
            self._queue_id("manuell")
            return
        protection_token=None
        try:
            protection_token=self._begin_rf_exclusive("Rufzeichenbake")
            self.id_in_progress=True
            self.pending_id=False
            self.id_channel_free_since=None
            proc=self.play_to_virtual(p,"beacon")
            self.id_proc=proc
            self.log(f"Rufzeichenbake gestartet: {Path(p).name} – VoIP→HF geschützt.")
            def poll_id():
                if proc.poll() is None:
                    QTimer.singleShot(100,poll_id)
                    return
                self.id_proc=None
                tail=max(300,self.hang.value()+150)
                self.log(f"Rufzeichenbake Audio beendet – HF-Schutz noch {tail} ms aktiv.")
                def finish_id():
                    self.id_in_progress=False
                    self.last_id=time.monotonic()
                    self._end_rf_exclusive(protection_token)
                    self.log(f"Rufzeichenbake beendet – Intervall neu gestartet: {self.id_interval.value()} Minuten.")
                QTimer.singleShot(tail,finish_id)
            QTimer.singleShot(100,poll_id)
        except Exception as e:
            self.id_in_progress=False
            self.id_proc=None
            if protection_token is not None:
                self._end_rf_exclusive(protection_token)
            self.show_copyable_error("Rufzeichen",str(e))

    def _try_send_pending_id(self,now):
        if not self.pending_id or self.id_in_progress:
            return
        if self._id_channel_busy():
            self.id_channel_free_since=None
            return
        if self.id_channel_free_since is None:
            self.id_channel_free_since=now
            self.log(f"Rufzeichenbake: Kanal frei – Freiwartezeit {self.id_free_wait_ms.value()} ms läuft.")
            return
        if (now-self.id_channel_free_since)*1000 >= self.id_free_wait_ms.value():
            self.send_id()

    def send_cw(self):
        try: make_cw(self.cw_text.text(),CW_FILE,self.cw_wpm.value(),self.cw_freq.value()); self.play_to_virtual(CW_FILE,"manual"); self.log(f"CW gesendet: {self.cw_text.text()}")
        except Exception as e: self.show_copyable_error("CW",str(e))
    def send_dtmf(self):
        try: make_dtmf(self.dtmf_text.text(),DTMF_FILE); self.play_to_virtual(DTMF_FILE,"manual"); self.log(f"DTMF gesendet: {self.dtmf_text.text()}")
        except Exception as e: self.show_copyable_error("DTMF",str(e))

    def tick(self):
        if getattr(self, "_restore_transmission_blocked", False):
            return

        self.update_cos_label()
        self.routing_watchdog_tick()
        if getattr(self,"rf_exclusive_active",False):
            self._sync_parrot_voip_playback_mute()
        now=time.monotonic()
        self._protection_tick(now)
        if self.rx_status.text() == "● FUNK RX SPERRZEIT" and now >= self.rx_ignore_until:
            self.rx_status.setText("● FUNK RX FREI")
            self._set_big_rx_status(False)
        if self.tx and self.tx_since and now-self.tx_since>self.tot.value():
            tx_duration=now-self.tx_since
            sink_id=self._funkgateway_sink_id()
            names=[]
            for stream in self._read_sink_inputs():
                if sink_id and stream.get("sink") == sink_id:
                    name=stream.get("app") or stream.get("binary") or stream.get("media") or f"Stream {stream.get('id','?')}"
                    if name not in names:
                        names.append(name)
            detail=", ".join(names) if names else "kein zuordenbarer Audiostream"
            self.log(f"TOT: maximale Sendezeit überschritten nach {tx_duration:.1f} s. Aktiv auf FunkGateway_TX: {detail}")
            self.emergency()
            QMessageBox.warning(self,"TOT","Maximale Sendezeit erreicht. PTT wurde abgeschaltet. Details stehen im Protokoll.")
        self._try_arm_voip_tx_session()
        self._return_guard_tick(now)
        self._dtmf_tick(now)
        self._try_send_pending_id(now)
        if (not self.parrot_enabled.isChecked()) and self.id_auto.isChecked() and not self.pending_id and not self.id_in_progress and now-self.last_id>=self.id_interval.value()*60:
            self._queue_id("Intervall erreicht")
        self._parrot_tick(now)

    def save_cfg(self):
        if getattr(self, "_config_loading", False):
            return

        ensure_cfg(); data={"operating_mode":self.operating_mode.currentData(),
        "theme_mode":self.theme_mode.currentText(),"color_scheme":self.color_scheme.currentText(),"mode_colors":self.mode_colors.isChecked(),
        "banner_enabled":self.banner_enabled.isChecked(),"banner_path":self.banner_path.text(),
        "advanced_ui":self.advanced_ui.isChecked(),
        "view_level":self._view_level_value(),
        "pc_ts_commander_manual":self.pc_ts_commander_manual.isChecked(),
        "pc_parrot_input":self.pc_parrot_input.currentData(),"pc_parrot_output":self.pc_parrot_output.currentData(),
        "pc_hw_port_enable":self.pc_hw_port_enable.isChecked(),"pc_hw_port":self.pc_hw_port.currentData(),
        "pc_hw_port_restore":self.pc_hw_port_restore.isChecked(),"pc_hw_port_watchdog":self.pc_hw_port_watchdog.isChecked(),
        "pc_parrot_seconds":self.pc_parrot_seconds.value(),
        "voip_parrot_enabled":self.voip_parrot_enabled.isChecked(),
        "voip_parrot_input":self.voip_parrot_input.currentData(),
        "voip_parrot_expert_source":self.voip_parrot_expert_source.isChecked(),
        "voip_parrot_threshold":self.voip_parrot_threshold.value(),
        "voip_parrot_prebuffer_ms":self.voip_parrot_prebuffer_ms.value(),
        "voip_parrot_hang_ms":self.voip_parrot_hang_ms.value(),
        "voip_parrot_delay_ms":self.voip_parrot_delay_ms.value(),
        "voip_parrot_max_seconds":self.voip_parrot_max_seconds.value(),
        "voip_parrot_guard_ms":self.voip_parrot_guard_ms.value(),
        "voip_parrot_auto_route":self.voip_parrot_auto_route.isChecked(),
        "voip_parrot_commander":self.voip_parrot_commander.isChecked(),
        "parrot_channel_commander":self.parrot_channel_commander.isChecked(),
        "ptt_method":self.ptt_method.currentText(),"com_port":self.selected_port(),"com_line":self.com_line.currentText(),
        "cm_dev":self.cm_dev.text(),"gpio_chip":self.gpio_chip.text(),"gpio_line":self.gpio_line.value(),"invert":self.invert.isChecked(),
        "lead":self.lead.value(),"tot":self.tot.value(),"target_sink":self.target_sink.currentData(),"threshold":self.threshold.value(),
        "hang":self.hang.value(),"tx_gain_db":self.tx_gain.value(),"rx_source":self.rx_source.currentData(),
        "rx_hw_port_enable":self.rx_hw_port_enable.isChecked(),"rx_hw_port":(getattr(self,"rx_hw_port_target",None) or self.rx_hw_port.currentData()),
        "rx_hw_port_restore":self.rx_hw_port_restore.isChecked(),
        "rx_hw_port_watchdog":self.rx_hw_port_watchdog.isChecked(),
        "rx_threshold":self.rx_threshold.value(),"rx_hang":self.rx_hang.value(),"rx_gain_db":self.rx_gain.value(),
        "rx_hysteresis_db":self.rx_hysteresis.value(),"rx_min_signal_ms":self.rx_min_signal.value(),"rx_ignore_after_roger_ms":self.rx_ignore_after_roger.value(),
        "roger_min_free_ms":self.roger_min_free.value(),"roger_cooldown_ms":self.roger_cooldown.value(),"diagnostic_mode":self.diagnostic_mode.isChecked(),
        "verbose_log":self.verbose_log.isChecked(),
        "voip_roger_enabled":self.voip_roger_enabled.isChecked(),
        "voip_roger_platforms":{
            key:box.isChecked()
            for key,box in self.voip_roger_platforms.items()
        },
        "voip_roger_type":self.voip_roger_type.currentText(),
        "voip_roger_delay":self.voip_roger_delay.value(),
        "voip_roger_tail":self.voip_roger_tail.value(),
        "voip_roger_freq":self.voip_roger_freq.value(),
        "voip_roger_wpm":self.voip_roger_wpm.value(),
        "voip_roger_volume":self.voip_roger_volume.value(),
        "voip_roger_wav":self.voip_roger_wav.text(),
        "roger_type":self.roger_type.currentText(),"roger_delay":self.roger_delay.value(),"roger_freq":self.roger_freq.value(),"roger_wpm":self.roger_wpm.value(),
        "roger_volume":self.roger_volume.value(),"roger_wav":self.roger_wav.text(),"id_file":self.id_file.text(),"id_interval":self.id_interval.value(),"id_record_seconds":self.id_record_seconds.value(),
        "id_auto":self.id_auto.isChecked(),"id_wait_free":self.id_wait_free.isChecked(),"id_free_wait_ms":self.id_free_wait_ms.value(),"cw_text":self.cw_text.text(),
        "ts_enabled":self.ts_enabled.isChecked(),"ts_commander_enabled":self.ts_commander_enabled.isChecked(),
        "ts_host":self.ts_host.text(),"ts_port":self.ts_port.value(),"ts_api_key":self.ts_api_key.text(),
        "mumble_enabled":self.mumble_enabled.isChecked(),"voip_hf_voice_filter":self.voip_hf_voice_filter.isChecked(),"mumble_ice_mode":self.mumble_ice_mode.currentData(),
        "mumble_ice_host":self.mumble_ice_host.text(),"mumble_ice_port":self.mumble_ice_port.value(),"mumble_ice_server_id":self.mumble_ice_server_id.value(),
        "dtmf_enabled":self.dtmf_enabled.isChecked(),"dtmf_suppress_voip":self.dtmf_suppress_voip.isChecked(),
        "dtmf_start_char":self.dtmf_start_char.text(),"dtmf_end_char":self.dtmf_end_char.text(),
        "dtmf_interdigit_ms":self.dtmf_interdigit_ms.value(),"dtmf_session_max_s":self.dtmf_session_max_s.value(),
        "dtmf_release_ms":self.dtmf_release_ms.value(),
        "dtmf_auth_enabled":self.dtmf_auth_enabled.isChecked(),
        "dtmf_auth_method":self.dtmf_auth_method.currentData(),
        "dtmf_auth_prefix":self.dtmf_auth_prefix.text(),
        "dtmf_auth_logout_code":self.dtmf_auth_logout_code.text(),
        "dtmf_auth_valid_s":self.dtmf_auth_valid_s.value(),
        "dtmf_auth_max_attempts":self.dtmf_auth_max_attempts.value(),
        "dtmf_auth_lockout_s":self.dtmf_auth_lockout_s.value(),
        "dtmf_auth_pin_salt":self.dtmf_auth_pin_salt,
        "dtmf_auth_pin_hash":self.dtmf_auth_pin_hash,
        "dtmf_totp_secret":self.dtmf_totp_secret,
        "dtmf_totp_last_counter":self.dtmf_totp_last_counter,
        "dtmf_totp_digits":self.dtmf_totp_digits.value(),
        "dtmf_totp_period":self.dtmf_totp_period.value(),
        "dtmf_totp_window":self.dtmf_totp_window.value(),
        "dtmf_totp_label":self.dtmf_totp_label.text(),
        "dtmf_totp_account":self.dtmf_totp_account.text(),
        "dtmf_auth_success_wav":self.dtmf_auth_success_wav.text(),
        "dtmf_auth_required_wav":self.dtmf_auth_required_wav.text(),
        "dtmf_auth_failed_wav":self.dtmf_auth_failed_wav.text(),
        "dtmf_auth_req_parrot":self.dtmf_auth_req_parrot.isChecked(),
        "dtmf_auth_req_voip":self.dtmf_auth_req_voip.isChecked(),
        "dtmf_auth_req_ts_mute":self.dtmf_auth_req_ts_mute.isChecked(),
        "dtmf_auth_req_ts_unmute":self.dtmf_auth_req_ts_unmute.isChecked(),
        "dtmf_auth_req_ts_deaf":self.dtmf_auth_req_ts_deaf.isChecked(),
        "dtmf_auth_req_ts_undeaf":self.dtmf_auth_req_ts_undeaf.isChecked(),
        "dtmf_auth_req_mumble_mute":self.dtmf_auth_req_mumble_mute.isChecked(),
        "dtmf_auth_req_mumble_unmute":self.dtmf_auth_req_mumble_unmute.isChecked(),
        "dtmf_auth_req_mumble_deaf":self.dtmf_auth_req_mumble_deaf.isChecked(),
        "dtmf_auth_req_mumble_undeaf":self.dtmf_auth_req_mumble_undeaf.isChecked(),
        "dtmf_ts_room_auth":[cb.isChecked() for cb in self.dtmf_ts_room_auth],
        "dtmf_mumble_room_auth":[cb.isChecked() for cb in self.dtmf_mumble_room_auth],
        "dtmf_code_parrot_on":self.dtmf_code_parrot_on.text(),"dtmf_code_voip_on":self.dtmf_code_voip_on.text(),
        "dtmf_code_ts_mute":self.dtmf_code_ts_mute.text(),"dtmf_code_ts_unmute":self.dtmf_code_ts_unmute.text(),
        "dtmf_code_ts_deaf":self.dtmf_code_ts_deaf.text(),"dtmf_code_ts_undeaf":self.dtmf_code_ts_undeaf.text(),
        "dtmf_code_mumble_mute":self.dtmf_code_mumble_mute.text(),"dtmf_code_mumble_unmute":self.dtmf_code_mumble_unmute.text(),
        "dtmf_code_mumble_deaf":self.dtmf_code_mumble_deaf.text(),"dtmf_code_mumble_undeaf":self.dtmf_code_mumble_undeaf.text(),
        "dtmf_ack_enabled":self.dtmf_ack_enabled.isChecked(),
        "dtmf_ack_tail_ms":self.dtmf_ack_tail_ms.value(),
        "dtmf_ack_parrot_wav":self.dtmf_ack_parrot_wav.text(),
        "dtmf_ack_voip_wav":self.dtmf_ack_voip_wav.text(),
        "dtmf_ack_default_wav":self.dtmf_ack_default_wav.text(),
        "dtmf_ts_rooms":self._save_dtmf_room_rows(self.dtmf_ts_room_rows),
        "dtmf_mumble_rooms":self._save_dtmf_room_rows(self.dtmf_mumble_room_rows),
        "mumble_slice":self.mumble_slice.text(),"mumble_ssh_host":self.mumble_ssh_host.text(),"mumble_ssh_port":self.mumble_ssh_port.value(),
        "mumble_ssh_user":self.mumble_ssh_user.text(),"mumble_gateway_name":self.mumble_gateway_name.text(),
        "mumble_bridge_url":self.mumble_bridge_url.text(),
        "mumble_disturbance_rooms":self.mumble_disturbance_rooms,
        "protect_rx_enabled":self.protect_rx_enabled.isChecked(),"protect_rx_seconds":self.protect_rx_seconds.value(),
        "protect_auto_unmute":self.protect_auto_unmute.isChecked(),"protect_unmute_seconds":self.protect_unmute_seconds.value(),
        "protect_require_rx_free":self.protect_require_rx_free.isChecked(),"protect_free_seconds":self.protect_free_seconds.value(),
        "protect_free_threshold":self.protect_free_threshold.value(),"protect_move_to_room":self.protect_move_to_room.isChecked(),
        "protect_return_channel":self.protect_return_channel.isChecked(),"protect_move_to_mumble_room":self.protect_move_to_mumble_room.isChecked(),
        "protect_return_mumble_channel":self.protect_return_mumble_channel.isChecked(),"protect_room_enabled":self.protect_room_enabled.isChecked(),
        "protect_room_repeat":self.protect_room_repeat.isChecked(),"protect_room_repeat_min":self.protect_room_repeat_min.value(),
        "protect_mute_wav":self.protect_mute_wav.text(),"protect_room_wav":self.protect_room_wav.text(),
        "protect_restore_wav":self.protect_restore_wav.text(),"protection_ts_rooms":self.protection_ts_rooms,
        "return_guard_enabled":self.return_guard_enabled.isChecked(),
        "return_after_voip":self.return_after_voip.isChecked(),"return_after_beacon":self.return_after_beacon.isChecked(),
        "return_after_roger":self.return_after_roger.isChecked(),"return_after_protection":self.return_after_protection.isChecked(),
        "return_after_manual":self.return_after_manual.isChecked(),"return_guard_ms":self.return_guard_ms.value(),
        "return_max_tail_ms":self.return_max_tail_ms.value(),"return_real_passage_ms":self.return_real_passage_ms.value(),
        "return_repeat_wait_ms":self.return_repeat_wait_ms.value(),"return_window_s":self.return_window_s.value(),
        "return_count_limit":self.return_count_limit.value(),"return_escalate":self.return_escalate.isChecked(),
        "return_move_rooms":self.return_move_rooms.isChecked(),"return_lost_wav":self.return_lost_wav.text(),
        "update_check_start":self.update_check_start.isChecked(),
        "update_auto_install":self.update_auto_install.isChecked(),
        "update_desktop_shortcut":self.update_desktop_shortcut.isChecked(),
        "parrot_enabled":self.parrot_enabled.isChecked(),"parrot_max_seconds":self.parrot_max_seconds.value(),
        "parrot_rx_prebuffer_ms":self.parrot_rx_prebuffer_ms.value(),
        "parrot_delay_ms":self.parrot_delay_ms.value(),"parrot_lead_ms":self.parrot_lead_ms.value(),"parrot_mute_voip":self.parrot_mute_voip.isChecked(),
        "parrot_return_guard":self.parrot_return_guard.isChecked(),"parrot_roger":self.parrot_roger.isChecked(),
        "parrot_beacon_enabled":self.parrot_beacon_enabled.isChecked(),"parrot_beacon_file":self.parrot_beacon_file.text(),
        "parrot_beacon_interval":self.parrot_beacon_interval.value(),"parrot_beacon_free_wait_ms":self.parrot_beacon_free_wait_ms.value(),
        "parrot_beacon_lead_ms":self.parrot_beacon_lead_ms.value(),"parrot_beacon_tail_ms":self.parrot_beacon_tail_ms.value()}
        data["audio_latency"] = self._audio_latency_from_ui().to_dict()
        if hasattr(self,"frn_panel"):
            data["frn"]=self.frn_panel.to_config()
        if hasattr(self,"zello_panel"):
            data["zello"]=self.zello_panel.to_config()
        CFG_FILE.write_text(json.dumps(data,indent=2),encoding="utf-8")
        try: CFG_FILE.chmod(0o600)
        except Exception: pass

    def load_cfg(self):
        """Prevent configuration writes during restoration."""
        if getattr(self, "_config_loading", False):
            return

        self._config_loading = True

        try:
            self._load_cfg_impl()
        finally:
            self._config_loading = False

    def _load_cfg_impl(self):
        from funkgateway.audio_latency import AudioLatencyConfig

        self._wanted_sink=None; self._wanted_rx_source=None

        if not CFG_FILE.exists():
            self._set_audio_latency_ui(AudioLatencyConfig())
            return

        try:
            d=json.loads(CFG_FILE.read_text(encoding="utf-8"))
            self._set_audio_latency_ui(
                AudioLatencyConfig.from_dict(d.get("audio_latency"))
            )
            mode=str(d.get("operating_mode","gateway") or "gateway")
            mi=self.operating_mode.findData(mode)
            if mi>=0:
                self.operating_mode.blockSignals(True)
                self.operating_mode.setCurrentIndex(mi)
                self.operating_mode.blockSignals(False)
            ti=self.theme_mode.findText(str(d.get("theme_mode","System") or "System"))
            if ti>=0: self.theme_mode.setCurrentIndex(ti)
            si=self.color_scheme.findText(str(d.get("color_scheme","Funk Blau") or "Funk Blau"))
            if si>=0: self.color_scheme.setCurrentIndex(si)
            self.mode_colors.setChecked(bool(d.get("mode_colors",True)))
            self.banner_path.setText(str(d.get("banner_path","") or ""))
            self.banner_enabled.blockSignals(True)
            self.banner_enabled.setChecked(bool(d["banner_enabled"]) if "banner_enabled" in d else True)
            self.banner_enabled.blockSignals(False)
            self._load_banner_pixmap(self.banner_path.text())
            if hasattr(self,"start_banner"):
                self.start_banner.setVisible(bool(self.banner_enabled.isChecked() and not getattr(self,"_banner_original_pixmap",QPixmap()).isNull()))
                if self.banner_enabled.isChecked():
                    QTimer.singleShot(0,self._update_banner_pixmap)
            requested=str(d.get("view_level") or (
                "developer" if d.get("advanced_ui",False) else "simple"
            ))
            level_index=self.view_level.findData(requested)
            self.view_level.blockSignals(True)
            self.view_level.setCurrentIndex(level_index if level_index>=0 else 1)
            self.view_level.blockSignals(False)
            self.advanced_ui.blockSignals(True)
            self.advanced_ui.setChecked(self._view_level_value()!="simple")
            self.advanced_ui.blockSignals(False)
            self.pc_ts_commander_manual.setChecked(bool(d.get("pc_ts_commander_manual",False)))
            self.pc_parrot_seconds.setValue(int(d.get("pc_parrot_seconds",5) or 5))
            self._wanted_pc_parrot_input=d.get("pc_parrot_input")
            self._wanted_pc_parrot_output=d.get("pc_parrot_output")
            self._wanted_pc_hw_port=d.get("pc_hw_port")
            self.pc_hw_port_enable.blockSignals(True)
            self.pc_hw_port_enable.setChecked(bool(d.get("pc_hw_port_enable",False)))
            self.pc_hw_port_enable.blockSignals(False)
            self.pc_hw_port_restore.setChecked(bool(d.get("pc_hw_port_restore",True)))
            self.pc_hw_port_watchdog.setChecked(bool(d.get("pc_hw_port_watchdog",True)))
            self.voip_parrot_expert_source.setChecked(bool(d.get("voip_parrot_expert_source",False)))
            self._wanted_voip_parrot_input=d.get("voip_parrot_input")
            self.voip_parrot_threshold.setValue(int(d.get("voip_parrot_threshold",-42) or -42))
            self.voip_parrot_prebuffer_ms.setValue(int(d.get("voip_parrot_prebuffer_ms",1500) or 0))
            self.voip_parrot_hang_ms.setValue(int(d.get("voip_parrot_hang_ms",700) or 700))
            self.voip_parrot_delay_ms.setValue(int(d.get("voip_parrot_delay_ms",750) or 0))
            self.voip_parrot_max_seconds.setValue(int(d.get("voip_parrot_max_seconds",30) or 30))
            self.voip_parrot_guard_ms.setValue(int(d.get("voip_parrot_guard_ms",1200) or 0))
            self.voip_parrot_auto_route.setChecked(bool(d.get("voip_parrot_auto_route",True)))
            self.voip_parrot_commander.setChecked(bool(d.get("voip_parrot_commander",False)))
            self.parrot_channel_commander.setChecked(bool(d.get("parrot_channel_commander",False)))
            self.voip_parrot_enabled.blockSignals(True)
            self.voip_parrot_enabled.setChecked(bool(d.get("voip_parrot_enabled",False)))
            self.voip_parrot_enabled.blockSignals(False)
            for combo,val in ((self.ptt_method,d.get("ptt_method")),(self.com_line,d.get("com_line"))):
                i=combo.findText(val or "")
                if i>=0: combo.setCurrentIndex(i)
            self._wanted_port=d.get("com_port",""); self.cm_dev.setText(d.get("cm_dev","/dev/hidraw0")); self.gpio_chip.setText(d.get("gpio_chip","/dev/gpiochip0"))
            self.gpio_line.setValue(d.get("gpio_line",3)); self.invert.setChecked(d.get("invert",False)); self.lead.setValue(d.get("lead",250)); self.tot.setValue(d.get("tot",180))
            self.threshold.setValue(d.get("threshold",-42)); self.hang.setValue(d.get("hang",550))
            self.tx_gain.setValue(int(d.get("tx_gain_db",0) or 0))
            self._wanted_rx_source=d.get("rx_source")
            self._wanted_rx_hw_port=d.get("rx_hw_port")
            self.rx_hw_port_target=d.get("rx_hw_port")
            self.rx_hw_port_enable.blockSignals(True)
            self.rx_hw_port_enable.setChecked(bool(d.get("rx_hw_port_enable",False)))
            self.rx_hw_port_enable.blockSignals(False)
            self.rx_hw_port_restore.blockSignals(True)
            self.rx_hw_port_restore.setChecked(bool(d.get("rx_hw_port_restore",True)))
            self.rx_hw_port_restore.blockSignals(False)
            self.rx_hw_port_watchdog.blockSignals(True)
            self.rx_hw_port_watchdog.setChecked(bool(d.get("rx_hw_port_watchdog",True)))
            self.rx_hw_port_watchdog.blockSignals(False)
            self.rx_threshold.setValue(d.get("rx_threshold",-45)); self.rx_hang.setValue(d.get("rx_hang",550))
            self.rx_gain.setValue(int(d.get("rx_gain_db",0) or 0))
            self.rx_hysteresis.setValue(int(d.get("rx_hysteresis_db",3) or 0))
            self.rx_min_signal.setValue(int(d.get("rx_min_signal_ms",200) or 0))
            self.rx_ignore_after_roger.setValue(int(d.get("rx_ignore_after_roger_ms",3000) or 0))
            self.roger_min_free.setValue(int(d.get("roger_min_free_ms",300) or 0))
            self.roger_cooldown.setValue(int(d.get("roger_cooldown_ms",5000) or 0))
            self.diagnostic_mode.setChecked(bool(d.get("diagnostic_mode",False)))
            self.verbose_log.setChecked(bool(d.get("verbose_log",False)))
            i=self.roger_type.findText(d.get("roger_type","Aus"));
            if i>=0: self.roger_type.setCurrentIndex(i)
            self.roger_delay.setValue(d.get("roger_delay",250)); self.roger_freq.setValue(d.get("roger_freq",800)); self.roger_wpm.setValue(d.get("roger_wpm",20))
            self.roger_volume.setValue(d.get("roger_volume",70)); self.roger_wav.setText(d.get("roger_wav",""))

            # Independent VoIP-to-RF Rogerbeep configuration.
            self.voip_roger_enabled.setChecked(
                d.get("voip_roger_enabled", False) is True
            )

            platforms = d.get("voip_roger_platforms", {})
            if not isinstance(platforms, dict):
                platforms = {}

            for key, box in self.voip_roger_platforms.items():
                value = platforms.get(key, True)
                box.setChecked(
                    value if isinstance(value, bool) else True
                )

            kind = d.get("voip_roger_type", "CW K (-.-)")
            index = (
                self.voip_roger_type.findText(kind)
                if isinstance(kind, str) else -1
            )
            self.voip_roger_type.setCurrentIndex(
                index if index >= 0 else 0
            )

            for widget, key, default in (
                (self.voip_roger_delay, "voip_roger_delay", 250),
                (self.voip_roger_tail, "voip_roger_tail", 150),
                (self.voip_roger_freq, "voip_roger_freq", 800),
                (self.voip_roger_wpm, "voip_roger_wpm", 20),
                (self.voip_roger_volume, "voip_roger_volume", 70),
            ):
                value = d.get(key, default)
                if (
                    type(value) is not int
                    or not widget.minimum() <= value <= widget.maximum()
                ):
                    value = default
                widget.setValue(value)

            wav_path = d.get("voip_roger_wav", "")
            self.voip_roger_wav.setText(
                wav_path if isinstance(wav_path, str) else ""
            )
            self.id_file.setText(d.get("id_file","")); self.id_interval.setValue(d.get("id_interval",10))
            self.id_record_seconds.setValue(d.get("id_record_seconds",8)); self.id_auto.setChecked(d.get("id_auto",True)); self.id_wait_free.setChecked(d.get("id_wait_free",True)); self.id_free_wait_ms.setValue(int(d.get("id_free_wait_ms",1500) or 1500)); self.cw_text.setText(d.get("cw_text","")); self._wanted_sink=d.get("target_sink")
            self.ts_enabled.setChecked(bool(d.get("ts_enabled",False)))
            self.ts_commander_enabled.setChecked(bool(d.get("ts_commander_enabled",True)))
            self.ts_host.setText(d.get("ts_host","127.0.0.1"))
            self.ts_port.setValue(int(d.get("ts_port",25639) or 25639))
            self.ts_api_key.setText(d.get("ts_api_key",""))
            self.dtmf_enabled.setChecked(bool(d.get("dtmf_enabled",False)))
            self.dtmf_suppress_voip.setChecked(bool(d.get("dtmf_suppress_voip",True)))
            self.dtmf_start_char.setText(str(d.get("dtmf_start_char","*") or "*")[:1])
            self.dtmf_end_char.setText(str(d.get("dtmf_end_char","#") or "#")[:1])
            self.dtmf_interdigit_ms.setValue(int(d.get("dtmf_interdigit_ms",2000) or 2000))
            self.dtmf_session_max_s.setValue(int(d.get("dtmf_session_max_s",10) or 10))
            self.dtmf_release_ms.setValue(int(d.get("dtmf_release_ms",250) or 250))
            self.dtmf_auth_enabled.setChecked(bool(d.get("dtmf_auth_enabled",False)))
            auth_method=str(d.get("dtmf_auth_method","pin") or "pin")
            auth_idx=self.dtmf_auth_method.findData(auth_method)
            if auth_idx>=0: self.dtmf_auth_method.setCurrentIndex(auth_idx)
            self.dtmf_auth_prefix.setText(d.get("dtmf_auth_prefix","*00*"))
            self.dtmf_auth_logout_code.setText(d.get("dtmf_auth_logout_code","*00*0#"))
            self.dtmf_auth_valid_s.setValue(int(d.get("dtmf_auth_valid_s",180) or 180))
            self.dtmf_auth_max_attempts.setValue(int(d.get("dtmf_auth_max_attempts",3) or 3))
            self.dtmf_auth_lockout_s.setValue(int(d.get("dtmf_auth_lockout_s",60) or 60))
            self.dtmf_auth_pin_salt=str(d.get("dtmf_auth_pin_salt","") or "")
            self.dtmf_auth_pin_hash=str(d.get("dtmf_auth_pin_hash","") or "")
            self.dtmf_totp_secret=str(d.get("dtmf_totp_secret","") or "")
            self.dtmf_totp_last_counter=int(d.get("dtmf_totp_last_counter",-1) or -1)
            self.dtmf_totp_digits.setValue(int(d.get("dtmf_totp_digits",6) or 6))
            self.dtmf_totp_period.setValue(int(d.get("dtmf_totp_period",30) or 30))
            self.dtmf_totp_window.setValue(int(d.get("dtmf_totp_window",1) or 1))
            self.dtmf_totp_label.setText(d.get("dtmf_totp_label","FunkGateway"))
            self.dtmf_totp_account.setText(d.get("dtmf_totp_account","DTMF"))
            self._refresh_dtmf_totp_uri()
            self.dtmf_auth_success_wav.setText(d.get("dtmf_auth_success_wav",""))
            self.dtmf_auth_required_wav.setText(d.get("dtmf_auth_required_wav",""))
            self.dtmf_auth_failed_wav.setText(d.get("dtmf_auth_failed_wav",""))
            self.dtmf_auth_req_parrot.setChecked(bool(d.get("dtmf_auth_req_parrot",True)))
            self.dtmf_auth_req_voip.setChecked(bool(d.get("dtmf_auth_req_voip",True)))
            self.dtmf_auth_req_ts_mute.setChecked(bool(d.get("dtmf_auth_req_ts_mute",True)))
            self.dtmf_auth_req_ts_unmute.setChecked(bool(d.get("dtmf_auth_req_ts_unmute",True)))
            self.dtmf_auth_req_ts_deaf.setChecked(bool(d.get("dtmf_auth_req_ts_deaf",True)))
            self.dtmf_auth_req_ts_undeaf.setChecked(bool(d.get("dtmf_auth_req_ts_undeaf",True)))
            self.dtmf_auth_req_mumble_mute.setChecked(bool(d.get("dtmf_auth_req_mumble_mute",True)))
            self.dtmf_auth_req_mumble_unmute.setChecked(bool(d.get("dtmf_auth_req_mumble_unmute",True)))
            self.dtmf_auth_req_mumble_deaf.setChecked(bool(d.get("dtmf_auth_req_mumble_deaf",True)))
            self.dtmf_auth_req_mumble_undeaf.setChecked(bool(d.get("dtmf_auth_req_mumble_undeaf",True)))
            ts_auth=d.get("dtmf_ts_room_auth",[True]*5)
            mum_auth=d.get("dtmf_mumble_room_auth",[True]*5)
            if isinstance(ts_auth,list):
                for cb,val in zip(self.dtmf_ts_room_auth,ts_auth): cb.setChecked(bool(val))
            if isinstance(mum_auth,list):
                for cb,val in zip(self.dtmf_mumble_room_auth,mum_auth): cb.setChecked(bool(val))
            if (self.dtmf_auth_method.currentData() or "pin")=="totp":
                self.dtmf_auth_status.setText("AUTH: TOTP eingerichtet; nicht angemeldet" if self.dtmf_totp_secret else "AUTH: kein TOTP-Geheimnis")
            else:
                self.dtmf_auth_status.setText("AUTH: PIN gesetzt; nicht angemeldet" if self.dtmf_auth_pin_hash else "AUTH: kein PIN gesetzt")
            self.dtmf_code_parrot_on.setText(d.get("dtmf_code_parrot_on","*91#"))
            self.dtmf_code_voip_on.setText(d.get("dtmf_code_voip_on","*90#"))
            self.dtmf_code_ts_mute.setText(d.get("dtmf_code_ts_mute","*51#"))
            self.dtmf_code_ts_unmute.setText(d.get("dtmf_code_ts_unmute","*52#"))
            self.dtmf_code_ts_deaf.setText(d.get("dtmf_code_ts_deaf","*53#"))
            self.dtmf_code_ts_undeaf.setText(d.get("dtmf_code_ts_undeaf","*54#"))
            self.dtmf_code_mumble_mute.setText(d.get("dtmf_code_mumble_mute","*61#"))
            self.dtmf_code_mumble_unmute.setText(d.get("dtmf_code_mumble_unmute","*62#"))
            self.dtmf_code_mumble_deaf.setText(d.get("dtmf_code_mumble_deaf","*63#"))
            self.dtmf_code_mumble_undeaf.setText(d.get("dtmf_code_mumble_undeaf","*64#"))
            self.dtmf_ack_enabled.setChecked(bool(d.get("dtmf_ack_enabled",True)))
            self.dtmf_ack_tail_ms.setValue(int(d.get("dtmf_ack_tail_ms",2500) or 2500))
            self.dtmf_ack_parrot_wav.setText(d.get("dtmf_ack_parrot_wav",""))
            self.dtmf_ack_voip_wav.setText(d.get("dtmf_ack_voip_wav",""))
            self.dtmf_ack_default_wav.setText(d.get("dtmf_ack_default_wav",""))
            self._load_dtmf_room_rows(d.get("dtmf_ts_rooms",[]),self.dtmf_ts_room_rows,"TeamSpeak")
            self._load_dtmf_room_rows(d.get("dtmf_mumble_rooms",[]),self.dtmf_mumble_room_rows,"Mumble")
            self.mumble_enabled.setChecked(bool(d.get("mumble_enabled",False)))
            self.voip_hf_voice_filter.setChecked(bool(d.get("voip_hf_voice_filter",True)))
            i=self.mumble_ice_mode.findData(d.get("mumble_ice_mode","off"));
            if i>=0: self.mumble_ice_mode.setCurrentIndex(i)
            self.mumble_ice_host.setText(d.get("mumble_ice_host","127.0.0.1")); self.mumble_ice_port.setValue(int(d.get("mumble_ice_port",6502) or 6502)); self.mumble_ice_server_id.setValue(int(d.get("mumble_ice_server_id",1) or 1))
            self.mumble_slice.setText(d.get("mumble_slice","")); self.mumble_ssh_host.setText(d.get("mumble_ssh_host","")); self.mumble_ssh_port.setValue(int(d.get("mumble_ssh_port",22) or 22)); self.mumble_ssh_user.setText(d.get("mumble_ssh_user","")); self.mumble_gateway_name.setText(d.get("mumble_gateway_name","")); self.mumble_bridge_url.setText(d.get("mumble_bridge_url",""))
            rooms=d.get("mumble_disturbance_rooms",{}); self.mumble_disturbance_rooms=rooms if isinstance(rooms,dict) else {}
            room=self.mumble_disturbance_rooms.get(self._mumble_server_key())
            if room: self.mumble_disturbance_status.setText(f"Mumble-Störungsraum: {room.get('name','?')} (CID {room.get('cid','?')})")
            self.protect_rx_enabled.setChecked(bool(d.get("protect_rx_enabled",False)))
            self.protect_rx_seconds.setValue(int(d.get("protect_rx_seconds",180) or 180))
            self.protect_auto_unmute.setChecked(bool(d.get("protect_auto_unmute",False)))
            self.protect_unmute_seconds.setValue(int(d.get("protect_unmute_seconds",60) or 60))
            self.protect_require_rx_free.setChecked(bool(d.get("protect_require_rx_free",True)))
            self.protect_free_seconds.setValue(int(d.get("protect_free_seconds",3) or 3))
            self.protect_free_threshold.setValue(int(d.get("protect_free_threshold",-30) or -30))
            self.protect_move_to_room.setChecked(bool(d.get("protect_move_to_room",False)))
            self.protect_return_channel.setChecked(bool(d.get("protect_return_channel",True)))
            self.protect_move_to_mumble_room.setChecked(bool(d.get("protect_move_to_mumble_room",False)))
            self.protect_return_mumble_channel.setChecked(bool(d.get("protect_return_mumble_channel",True)))
            self.protect_room_enabled.setChecked(bool(d.get("protect_room_enabled",False)))
            self.protect_room_repeat.setChecked(bool(d.get("protect_room_repeat",True)))
            self.protect_room_repeat_min.setValue(int(d.get("protect_room_repeat_min",10) or 10))
            self.protect_mute_wav.setText(d.get("protect_mute_wav","")); self.protect_room_wav.setText(d.get("protect_room_wav","")); self.protect_restore_wav.setText(d.get("protect_restore_wav",""))
            self.return_guard_enabled.setChecked(bool(d.get("return_guard_enabled",True)))
            self.return_after_voip.setChecked(bool(d.get("return_after_voip",True)))
            self.return_after_beacon.setChecked(bool(d.get("return_after_beacon",True)))
            self.return_after_roger.setChecked(bool(d.get("return_after_roger",True)))
            self.return_after_protection.setChecked(bool(d.get("return_after_protection",True)))
            self.return_after_manual.setChecked(bool(d.get("return_after_manual",False)))
            self.return_guard_ms.setValue(int(d.get("return_guard_ms",3500) or 3500))
            self.return_max_tail_ms.setValue(int(d.get("return_max_tail_ms",2500) or 2500))
            self.return_real_passage_ms.setValue(int(d.get("return_real_passage_ms",5000) or 5000))
            self.return_repeat_wait_ms.setValue(int(d.get("return_repeat_wait_ms",3000) or 3000))
            self.return_window_s.setValue(int(d.get("return_window_s",30) or 30))
            self.return_count_limit.setValue(int(d.get("return_count_limit",3) or 3))
            self.return_escalate.setChecked(bool(d.get("return_escalate",True)))
            self.return_move_rooms.setChecked(bool(d.get("return_move_rooms",True)))
            self.return_lost_wav.setText(d.get("return_lost_wav",""))
            self.update_check_start.setChecked(bool(d.get("update_check_start",True)))
            self.update_auto_install.setChecked(bool(d.get("update_auto_install",True)))
            self.update_desktop_shortcut.setChecked(bool(d.get("update_desktop_shortcut",True)))
            self.update_desktop_shortcut.setEnabled(self.update_auto_install.isChecked())
            # Alte parrot_enabled-Werte dürfen den gespeicherten Modus nicht überschreiben.
            self.parrot_enabled.blockSignals(True)
            self.parrot_enabled.setChecked(mode=="radio_parrot")
            self.parrot_enabled.blockSignals(False)
            self.parrot_max_seconds.setValue(int(d.get("parrot_max_seconds",30) or 30))
            self.parrot_rx_prebuffer_ms.setValue(int(d.get("parrot_rx_prebuffer_ms",1500) or 1500))
            self.parrot_delay_ms.setValue(int(d.get("parrot_delay_ms",1000) or 1000))
            self.parrot_lead_ms.setValue(int(d.get("parrot_lead_ms",1200) or 1200))
            self.parrot_mute_voip.setChecked(bool(d.get("parrot_mute_voip",True)))
            self.parrot_return_guard.setChecked(bool(d.get("parrot_return_guard",True)))
            self.parrot_roger.setChecked(bool(d.get("parrot_roger",False)))
            self.parrot_beacon_enabled.setChecked(bool(d.get("parrot_beacon_enabled",True)))
            self.parrot_beacon_file.setText(d.get("parrot_beacon_file",""))
            self.parrot_beacon_interval.setValue(int(d.get("parrot_beacon_interval",10) or 10))
            self.parrot_beacon_free_wait_ms.setValue(int(d.get("parrot_beacon_free_wait_ms",1500) or 1500))
            self.parrot_beacon_lead_ms.setValue(int(d.get("parrot_beacon_lead_ms",1200) or 1200))
            self.parrot_beacon_tail_ms.setValue(int(d.get("parrot_beacon_tail_ms",800) or 800))
            rooms=d.get("protection_ts_rooms",{})
            self.protection_ts_rooms=rooms if isinstance(rooms,dict) else {}
            if hasattr(self,"frn_panel"):
                self.frn_panel.load_config(d.get("frn",{}))
            if hasattr(self,"zello_panel"):
                self.zello_panel.load_config(d.get("zello",{}))
        except Exception as e: self.log(f"Konfiguration konnte nicht vollständig geladen werden: {e}")



    def _default_wav_path(self, filename):
        p=DEFAULT_WAV_DIR / filename
        return str(p) if p.is_file() else ""

    def _apply_default_wavs(self):
        """Fill empty WAV slots from the shipped default_wavs directory.

        Existing custom paths are never overwritten. This also means an older
        configuration with already selected user recordings keeps them.
        """
        slots=(
            (self.roger_wav,"01_rogerbeep.wav"),
            (self.id_file,"02_rufzeichenbake.wav"),
            (self.parrot_beacon_file,"03_papageibake.wav"),
            (self.dtmf_auth_success_wav,"04_auth_erfolgreich.wav"),
            (self.dtmf_auth_required_wav,"05_auth_erforderlich.wav"),
            (self.dtmf_auth_failed_wav,"06_auth_fehlgeschlagen.wav"),
            (self.dtmf_ack_parrot_wav,"07_papagei_aktiv.wav"),
            (self.dtmf_ack_voip_wav,"08_gateway_aktiv.wav"),
            (self.dtmf_ack_default_wav,"09_befehl_ausgefuehrt.wav"),
            (self.protect_mute_wav,"10_gateway_stummgeschaltet.wav"),
            (self.protect_room_wav,"11_stoerungsraum.wav"),
            (self.protect_restore_wav,"12_gateway_wieder_aktiv.wav"),
            (self.return_lost_wav,"13_durchgang_nicht_uebertragen.wav"),
        )
        applied=0
        tooltip=(
            "FunkGateway liefert hierfür eine generische Standardansage mit. "
            "Du kannst diese jederzeit über „WAV auswählen“ durch eine eigene Ansage ersetzen."
        )
        migrated=0
        for field,filename in slots:
            field.setToolTip(tooltip)
            current=field.text().strip()
            default_path=self._default_wav_path(filename)
            if not current:
                if default_path:
                    field.setText(default_path)
                    applied+=1
                continue

            # Mitgelieferte Standard-WAVs wurden früher als absoluter Pfad in
            # den jeweiligen Versionsordner gespeichert. Nur eindeutig erkannte
            # default_wavs werden migriert; eigene Aufnahmen bleiben erhalten.
            old_path=Path(current).expanduser()
            if (not old_path.is_file()
                    and old_path.name==filename
                    and old_path.parent.name=="default_wavs"
                    and default_path):
                field.setText(default_path)
                migrated+=1
        if applied:
            self.log(f"Standard-WAVs: {applied} leere Ansage-Slots mit mitgelieferten Standardansagen belegt.")
        if migrated:
            self.log(f"Standard-WAVs: {migrated} veraltete Versionspfade auf den aktuellen Programmordner migriert.")

    def _default_wav_hint_label(self):
        note=QLabel(
            "Hinweis: FunkGateway liefert für diese WAV-Funktion eine generische deutsche "
            "Standardansage im Ordner <b>default_wavs</b> mit. Die Datei ist bereits "
            "voreingestellt und kann jederzeit über „WAV auswählen“ durch eine eigene Ansage "
            "ersetzt werden. Eigene bereits gespeicherte WAV-Pfade werden nicht überschrieben."
        )
        note.setWordWrap(True)
        return note


    def closeEvent(self,ev):
        """Shut down without leaving the desktop with an unresponsive window.

        Older releases performed every cleanup operation while the main window
        was still mapped.  A few individually bounded waits (audio workers,
        parrot processes or a Mumble SSH/Ice tunnel) could therefore add up
        long enough for GNOME to report "FunkGateway UI antwortet nicht".

        Hide/unmap the window first, stop Qt timers that could start fresh work,
        then perform the normal safety cleanup.  Each step is timed so a slow
        backend can be identified from the log on the next start.
        """
        if getattr(self, "_backup_export_busy", False):
            ev.ignore()

            self.backup_status_label.setText(
                "Bitte die laufende Datensicherung "
                "vor dem Beenden abschließen lassen."
            )
            return

        if getattr(self,"_shutdown_in_progress",False):
            ev.accept()
            return
        self._shutdown_in_progress=True

        started=time.monotonic()

        # Remove the mapped window before any potentially blocking backend
        # cleanup.  Processing the hide event once keeps GNOME/KDE from treating
        # a deliberately closing application as a frozen visible window.
        try:
            self.hide()
            QApplication.processEvents()
        except Exception:
            pass

        # Prevent periodic watchdogs/pollers from starting new work while the
        # resources below are being torn down.
        for obj in self.findChildren(QTimer):
            try:
                obj.stop()
            except Exception:
                pass

        def step(label,func):
            t0=time.monotonic()
            try:
                func()
            except Exception as exc:
                try:
                    self.log(f"Beenden: {label} meldete Fehler: {exc}")
                except Exception:
                    pass
            dt=time.monotonic()-t0
            try:
                self.log(f"Beenden: {label} fertig ({dt:.2f} s).")
            except Exception:
                pass

        if hasattr(self,"frn_panel"):
            step("FRN trennen",self.frn_panel.disconnect_frn)

        step("PC-Mikrofonmonitor stoppen",self._stop_pc_mic_monitor)

        if getattr(self,"voip_parrot_running",False):
            step("VoIP-Papagei stoppen",self.stop_voip_parrot)
        if getattr(self,"pc_parrot_running",False):
            step("PC-Papagei stoppen",self.stop_pc_parrot)

        step("Konfiguration speichern",self.save_cfg)
        step("Gateway/Audio/PTT stoppen",self.stop_gateway)

        def close_teamspeak():
            try:
                if self.ts_commander_state:
                    self._configure_teamspeak()
                    self.ts_client.set_channel_commander(False)
            finally:
                self.ts_client.close()
        step("TeamSpeak schließen",close_teamspeak)

        # On application exit there is no need to synchronously wait up to two
        # seconds for an SSH tunnel.  SIGTERM is sufficient; the OS reaps the
        # child as the application exits.  This avoids a needless GUI-thread
        # stall while retaining the normal wait/kill behaviour everywhere else.
        def stop_mumble_tunnel_fast():
            proc=getattr(self.mumble_ice,"tunnel_proc",None)
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            self.mumble_ice.tunnel_proc=None
        step("Mumble-Tunnel stoppen",stop_mumble_tunnel_fast)

        if hasattr(self,"frn_global_hotkey"):
            step("globalen FRN-Hotkey stoppen",self.frn_global_hotkey.stop)
        if hasattr(self,"mumble_native_panel"):
            step("Native Mumble-Verbindung beenden",self.mumble_native_panel.shutdown_connection)
        if hasattr(self,"zello_panel"):
            step("Zello-Verbindung beenden",self.zello_panel.shutdown_connection)

        if self.ptt:
            step("PTT schließen",self.ptt.close)

        total=time.monotonic()-started
        try:
            self.log(f"Beenden abgeschlossen ({total:.2f} s).")
        except Exception:
            pass
        ev.accept()


    def _show_restore_release_dialog(self):
        """Explain the pending operating approval in plain language."""
        if not getattr(self, "_restored_startup", False):
            return False

        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Information)
        dialog.setWindowTitle(
            "Betriebsfreigabe nach Wiederherstellung"
        )
        dialog.setText(
            "Bitte überprüfen Sie Ihre aktuellen Einstellungen."
        )
        dialog.setInformativeText(
            "Bitte überprüfen Sie, ob die ausgewählten Audio- "
            "und PTT-Geräte zu Ihrem Computer passen.\n\n"
            "Bis zur Betriebsfreigabe bleibt FunkGateway "
            "im Ruhezustand."
        )

        later = dialog.addButton(
            "Später freigeben",
            QMessageBox.RejectRole,
        )

        release = dialog.addButton(
            "Jetzt freigeben",
            QMessageBox.AcceptRole,
        )

        dialog.setDefaultButton(later)
        dialog.setEscapeButton(later)
        dialog.exec()

        if dialog.clickedButton() is not release:
            return False

        callback = getattr(
            self,
            "_restore_release_callback",
            None,
        )

        if not callable(callback):
            QMessageBox.information(
                self,
                "Betriebsfreigabe",
                "Die Betriebsfreigabe ist noch nicht verfügbar."
            )
            return False

        return callback() is True


    def import_encrypted_backup(self):
        """Open the encrypted backup restoration dialog."""

        if (
            getattr(self, "_backup_export_busy", False)
            or getattr(self, "_backup_restore_busy", False)
            or getattr(self, "_shutdown_in_progress", False)
            or getattr(self, "_config_loading", False)
            or getattr(self, "_restored_startup", False)
        ):
            QMessageBox.information(
                self,
                "Datensicherung wiederherstellen",
                "Bitte schließen Sie zuerst den laufenden "
                "Sicherungs- oder Freigabevorgang ab."
            )
            return

        from funkgateway.backup_restore_dialog import (
            BackupRestoreDialog,
        )

        self._backup_restore_busy = True
        self.encrypted_restore_btn.setEnabled(False)
        self.encrypted_backup_btn.setEnabled(False)

        try:
            dialog = BackupRestoreDialog(
                CFG_DIR,
                parent=self,
            )

            dialog.exec()

            options = dialog.take_options()

            if options is None:
                return

            callback = getattr(
                self,
                "_execute_encrypted_restore",
                None,
            )

            if not callable(callback):
                QMessageBox.information(
                    self,
                    "Datensicherung wiederherstellen",
                    "Die Sicherungsdatei wurde erfolgreich "
                    "geprüft. Die Wiederherstellung ist in "
                    "dieser Entwicklungsversion noch nicht "
                    "freigegeben."
                )
                return

            callback(options)

        finally:
            self._backup_restore_busy = False
            if not getattr(
                self,
                "_restore_transmission_blocked",
                False,
            ):
                self.encrypted_restore_btn.setEnabled(True)
                self.encrypted_backup_btn.setEnabled(True)


    def _execute_encrypted_restore(self, options):
        """Close the current operation before authorizing restoration."""

        from funkgateway.backup_restore_launcher import (
            launch_restore_ui_process,
        )
        from funkgateway.backup_shutdown_coordinator import (
            RestoreShutdownCoordinator,
        )
        from funkgateway.backup_window_shutdown import (
            WindowRestoreShutdown,
        )
        from funkgateway.backup_resource_shutdown import (
            ResourceShutdownError,
            stop_resource_group,
            unique_resources,
        )

        if getattr(self, "_restore_transmission_blocked", False):
            return False

        repair = getattr(self, "venv_repair_process", None)

        if repair is not None and repair.poll() is None:
            QMessageBox.information(
                self,
                "Datensicherung wiederherstellen",
                "Bitte warten Sie, bis die laufende "
                "Programmreparatur abgeschlossen ist."
            )
            return False

        if QMessageBox.question(
            self,
            "Datensicherung wiederherstellen",
            "FunkGateway wird jetzt beendet, damit Ihre "
            "Einstellungen sicher übernommen werden können.\n\n"
            "Bitte warten Sie auf die Abschlussmeldung, bevor "
            "Sie FunkGateway erneut starten. "
            "Der Computer wird nicht neu gestartet.\n\n"
            "Möchten Sie fortfahren?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return False

        request = {
            "confirmed": options.confirmed,
            "acknowledge_warnings": options.acknowledge_warnings,
            "restore_zello": options.restore_zello,
            "overwrite_zello": options.overwrite_zello,
            "automatic_cleanup": options.automatic_cleanup,
            "retention_count": options.retention_count,
        }

        try:
            session = launch_restore_ui_process(
                options.prepared,
                request,
            )
        except Exception:
            QMessageBox.warning(
                self,
                "Wiederherstellung",
                "Die Wiederherstellung konnte nicht "
                "vorbereitet werden. Ihre Einstellungen "
                "wurden nicht durch die Sicherungsdatei ersetzt."
            )
            return False

        adapter = WindowRestoreShutdown(self)

        voip_processes = []
        voip_threads = []

        def capture_resources(obj, process_names, thread_names):
            if obj is None:
                return

            for name in process_names:
                resource = getattr(obj, name, None)
                if resource is not None:
                    voip_processes.append(resource)

            for name in thread_names:
                resource = getattr(obj, name, None)
                if resource is not None:
                    voip_threads.append(resource)

        def stop_voip():
            failures = []

            def attempt(callback):
                try:
                    callback()
                except Exception:
                    failures.append(True)

            frn = getattr(self, "frn_panel", None)
            mumble = getattr(self, "mumble_native_panel", None)
            zello = getattr(self, "zello_panel", None)
            ts = getattr(self, "ts_client", None)
            ice = getattr(self, "mumble_ice", None)

            frn_client = getattr(frn, "client", None)
            mumble_client = getattr(mumble, "client", None)

            capture_resources(
                frn_client,
                ("input_proc",),
                ("thread", "tx_thread", "play_thread"),
            )

            capture_resources(
                mumble_client,
                ("_rf_proc",),
                ("_thread", "_capture_thread", "_rf_capture_thread"),
            )

            capture_resources(
                zello,
                (),
                ("_audio_thread",),
            )

            capture_resources(
                getattr(zello, "_rx_playback_output", None),
                ("_proc",),
                (),
            )

            capture_resources(
                ice,
                ("tunnel_proc",),
                (),
            )

            for hotkey in (
                getattr(self, "frn_global_hotkey", None),
                getattr(mumble, "global_ptt_hotkey", None),
                getattr(zello, "_global_hotkey", None),
            ):
                if hotkey is None:
                    continue

                capture_resources(
                    hotkey, (), ("_listener",),
                )

                attempt(hotkey.stop)

            if frn is not None:
                attempt(frn.disconnect_frn)

            if mumble is not None:
                attempt(mumble.shutdown_connection)

            if zello is not None:
                attempt(zello.shutdown_connection)

                websocket = getattr(zello, "_ws", None)
                if websocket is not None:
                    attempt(websocket.abort)

            if ts is not None:
                def close_ts():
                    try:
                        if getattr(self, "ts_commander_state", False):
                            ts.set_channel_commander(False)
                    finally:
                        ts.close()

                attempt(close_ts)

            capture_resources(
                frn_client,
                ("input_proc",),
                ("thread", "tx_thread", "play_thread"),
            )

            capture_resources(
                mumble_client,
                ("_rf_proc",),
                ("_thread", "_capture_thread", "_rf_capture_thread"),
            )

            capture_resources(zello, (), ("_audio_thread",))

            attempt(
                lambda: stop_resource_group(
                    processes=voip_processes,
                    threads=voip_threads,
                )
            )

            if failures:
                raise ResourceShutdownError(
                    "VoIP-Abschaltung nicht bestätigt."
                )

            return True

        def verify_resources():
            adapter.stop_timers()
            adapter.verify_audio_shutdown()

            for process in unique_resources(voip_processes):
                if process.poll() is None:
                    raise ResourceShutdownError(
                        "VoIP-Prozess weiterhin aktiv."
                    )

            for thread in unique_resources(voip_threads):
                if thread.is_alive():
                    raise ResourceShutdownError(
                        "VoIP-Thread weiterhin aktiv."
                    )

            return True

        def save_configuration():
            from PySide6.QtCore import QSettings
            if getattr(self, "_config_loading", False):
                raise RuntimeError()

            self.save_cfg()

            panel = getattr(self, "mumble_native_panel", None)
            settings = getattr(panel, "settings", None)

            if settings is not None:
                settings.sync()

                if settings.status() != QSettings.NoError:
                    raise RuntimeError()

            return True

        coordinator = RestoreShutdownCoordinator(
            block_transmission=adapter.block_transmission,
            release_ptt=adapter.release_ptt,
            stop_timers=adapter.stop_timers,
            stop_audio=adapter.stop_audio,
            stop_voip=stop_voip,
            verify_resources=verify_resources,
            save_configuration=save_configuration,
        )

        try:
            report = coordinator.execute()

            if not coordinator.authorization_allowed:
                self.log(
                    "Wiederherstellung abgebrochen: "
                    + ", ".join(report.failed)
                )
                raise ResourceShutdownError(
                    "Abschaltung nicht vollständig bestätigt."
                )

        except Exception:
            try:
                session.cancel()
            except Exception:
                pass

            QMessageBox.warning(
                self,
                "Wiederherstellung abgebrochen",
                "FunkGateway konnte nicht alle Betriebsfunktionen "
                "sicher beenden.\n\n"
                "Die Sicherungsdatei wurde nicht eingespielt. "
                "Der Betrieb bleibt vorsorglich gesperrt.\n\n"
                "Bitte prüfen Sie, dass Ihr Funkgerät nicht sendet, "
                "und starten Sie FunkGateway anschließend neu."
            )
            return False

        try:
            session.authorize()

        except Exception:
            QMessageBox.warning(
                self,
                "Wiederherstellung",
                "Die Freigabe der Wiederherstellung konnte "
                "nicht eindeutig bestätigt werden. "
                "FunkGateway bleibt gesperrt und wird beendet."
            )

        finally:
            # The helper waits for this process to exit and
            # then acquires the exclusive configuration lock.
            # Do not run the legacy cleanup a second time.
            self._shutdown_in_progress = True
            self.close()
            QApplication.quit()

        return True
