"""Optional Zello credential backup and explicit restoration."""

import json

from .config_backup import (
    BackupError,
    _unique_json_object,
)


ZELLO_SERVICE = "FunkGateway.Zello"
ZELLO_ACCOUNT = "credentials"
ZELLO_CREDENTIALS_FILE = "zello-credentials.json"

MAX_CREDENTIAL_SIZE = 64 * 1024

CREDENTIAL_FIELDS = frozenset({
    "username",
    "password",
    "token",
})


class ZelloCredentialError(BackupError):
    """Zello credentials could not be processed safely."""


def _get_backend(backend):
    if backend is not None:
        return backend

    try:
        import keyring
        return keyring

    except Exception:
        raise ZelloCredentialError(
            "System-Schluesselbund nicht verfuegbar."
        ) from None


def read_zello_credentials(payload):
    """Validate credential data without accessing the system keyring."""

    if (
        not isinstance(payload, bytes)
        or not 1 <= len(payload) <= MAX_CREDENTIAL_SIZE
    ):
        raise ZelloCredentialError(
            "Ungueltige Zello-Zugangsdaten."
        )

    try:
        values = json.loads(
            payload.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )

    except (ValueError, BackupError, RecursionError):
        raise ZelloCredentialError(
            "Beschaedigte Zello-Zugangsdaten."
        ) from None

    if (
        not isinstance(values, dict)
        or set(values) != CREDENTIAL_FIELDS
        or any(
            not isinstance(value, str)
            for value in values.values()
        )
    ):
        raise ZelloCredentialError(
            "Ungueltige Struktur der Zello-Zugangsdaten."
        )

    username = values["username"]

    if (
        not username
        or username != username.strip()
        or len(username) > 1024
        or any(ord(char) < 32 for char in username)
    ):
        raise ZelloCredentialError(
            "Ungueltiger Zello-Benutzername."
        )

    if not values["password"] and not values["token"]:
        raise ZelloCredentialError(
            "Keine Zello-Anmeldedaten vorhanden."
        )

    return values


def export_zello_credentials(
    *,
    include=False,
    expected_username=None,
    backend=None,
):
    """Export credentials into memory only after explicit consent."""

    if type(include) is not bool:
        raise ZelloCredentialError(
            "Ungueltige Sicherungsoption."
        )

    if not include:
        return None

    if (
        not isinstance(expected_username, str)
        or not expected_username.strip()
    ):
        raise ZelloCredentialError(
            "Zello-Benutzername erforderlich."
        )

    backend = _get_backend(backend)

    try:
        stored = backend.get_password(
            ZELLO_SERVICE,
            ZELLO_ACCOUNT,
        )

    except Exception:
        raise ZelloCredentialError(
            "Zello-Schluesselbundeintrag nicht lesbar."
        ) from None

    if stored is None:
        return None

    if not isinstance(stored, str):
        raise ZelloCredentialError(
            "Ungueltiger Schluesselbundeintrag."
        )

    try:
        payload = stored.encode("utf-8")

    except UnicodeError:
        raise ZelloCredentialError(
            "Ungueltige Zello-Zugangsdaten."
        ) from None

    values = read_zello_credentials(payload)

    if values["username"] != expected_username.strip():
        raise ZelloCredentialError(
            "Zello-Schluesselbundeintrag gehoert "
            "zu einem anderen Benutzer."
        )

    return json.dumps(
        values,
        ensure_ascii=True,
        sort_keys=True,
    ).encode("utf-8")


def restore_zello_credentials(
    payload,
    *,
    confirmed=False,
    overwrite=False,
    expected_username=None,
    backend=None,
):
    """Restore one credential entry as a separately confirmed operation."""

    if confirmed is not True:
        raise ZelloCredentialError(
            "Zello-Wiederherstellung nicht bestaetigt."
        )

    if type(overwrite) is not bool:
        raise ZelloCredentialError(
            "Ungueltige Ueberschreiboption."
        )

    values = read_zello_credentials(payload)

    if (
        not isinstance(expected_username, str)
        or values["username"] != expected_username.strip()
    ):
        raise ZelloCredentialError(
            "Zello-Benutzername stimmt nicht ueberein."
        )

    backend = _get_backend(backend)

    try:
        previous = backend.get_password(
            ZELLO_SERVICE,
            ZELLO_ACCOUNT,
        )

    except Exception:
        raise ZelloCredentialError(
            "Vorhandener Schluesselbundeintrag "
            "konnte nicht geprueft werden."
        ) from None

    if previous is not None:
        if not isinstance(previous, str):
            raise ZelloCredentialError(
                "Ungueltiger vorhandener Schluesselbundeintrag."
            )

        try:
            old_values = read_zello_credentials(
                previous.encode("utf-8")
            )

        except (ZelloCredentialError, UnicodeError):
            old_values = None

        if old_values == values:
            return "unchanged"

        if not overwrite:
            raise ZelloCredentialError(
                "Vorhandene Zello-Zugangsdaten duerfen "
                "nicht ohne Bestaetigung ersetzt werden."
            )

    replacement = json.dumps(
        values,
        ensure_ascii=True,
        sort_keys=True,
    )

    try:
        backend.set_password(
            ZELLO_SERVICE,
            ZELLO_ACCOUNT,
            replacement,
        )

        stored = backend.get_password(
            ZELLO_SERVICE,
            ZELLO_ACCOUNT,
        )

        if stored != replacement:
            raise RuntimeError("Verification failed")

    except Exception:
        # Best-effort rollback of the single keyring entry.
        # The previous secret remains in process memory only.
        try:
            current = backend.get_password(
                ZELLO_SERVICE,
                ZELLO_ACCOUNT,
            )

            if current != previous:
                if previous is None:
                    backend.delete_password(
                        ZELLO_SERVICE,
                        ZELLO_ACCOUNT,
                    )
                else:
                    backend.set_password(
                        ZELLO_SERVICE,
                        ZELLO_ACCOUNT,
                        previous,
                    )

            if backend.get_password(
                ZELLO_SERVICE,
                ZELLO_ACCOUNT,
            ) != previous:
                raise RuntimeError("Rollback failed")

        except Exception:
            raise ZelloCredentialError(
                "Zello-Wiederherstellung und Ruecksetzung "
                "konnten nicht sicher bestaetigt werden."
            ) from None

        raise ZelloCredentialError(
            "Zello-Wiederherstellung fehlgeschlagen. "
            "Vorheriger Schluesselbundzustand wiederhergestellt."
        ) from None

    return "restored"


def zello_config_username(config_payload):
    """Return the configured Zello account without exposing credentials."""

    try:
        config = json.loads(
            config_payload.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
        )

        account = config.get("zello", {})

        if not isinstance(account, dict):
            raise ValueError()

        username = account.get("username", "")

        if not isinstance(username, str):
            raise ValueError()

    except (
        ValueError, AttributeError, TypeError,
        BackupError, RecursionError,
    ):
        raise ZelloCredentialError(
            "Ungueltige Zello-Konfigurationszuordnung."
        ) from None

    return username.strip()


def validate_zello_archive(files):
    """Validate optional archive credentials against config.json."""

    if ZELLO_CREDENTIALS_FILE not in files:
        return None

    values = read_zello_credentials(
        files[ZELLO_CREDENTIALS_FILE]
    )

    username = zello_config_username(
        files["config.json"]
    )

    if values["username"] != username:
        raise ZelloCredentialError(
            "Zello-Zugangsdaten passen nicht "
            "zur gesicherten Hauptkonfiguration."
        )

    return files[ZELLO_CREDENTIALS_FILE]
