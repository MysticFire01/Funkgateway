"""Shared application names and paths.

Keeping paths in one place makes the rest of the source easier to read.
"""
from pathlib import Path
import os

APP_NAME = "FunkGateway UI"
VERSION = "0.6.133"
CONFIG_DIR_OVERRIDE = os.environ.get(
    "FUNKGATEWAY_CONFIG_DIR", ""
).strip()

CFG_DIR = (
    Path(CONFIG_DIR_OVERRIDE).expanduser()
    if CONFIG_DIR_OVERRIDE
    else Path.home() / ".config" / "funkgateway-ui"
)
CFG_FILE = CFG_DIR / "config.json"
LOG_FILE = CFG_DIR / "gateway.log"
CW_FILE = CFG_DIR / "cw-id.wav"
DTMF_FILE = CFG_DIR / "dtmf.wav"
ID_RECORDING_FILE = CFG_DIR / "rufzeichen.wav"
ROGER_FILE = CFG_DIR / "rogerbeep.wav"
DEFAULT_WAV_DIR = Path(__file__).resolve().parents[1] / "default_wavs"


def ensure_cfg():
    """Create the per-user configuration directory if necessary."""
    CFG_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
