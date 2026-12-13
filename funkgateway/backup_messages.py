"""Human-readable backup reports without credential contents."""

WARNING_MESSAGES = {
    "missing": "Datei nicht gefunden",
    "invalid_reference": "Ungültiger Dateiverweis",
    "unsupported_type": "Nicht unterstützter Dateityp",
    "relative_path": "Relativer Dateipfad",
    "symlink": "Symbolische Verknüpfung",
    "not_regular": "Keine reguläre Datei",
    "certificate_expired": "Zertifikat abgelaufen",
    "certificate_not_yet_valid": "Zertifikat noch nicht gültig",
    "selected_certificate_missing":
        "Ausgewählte Mumble-Identität fehlt im Archiv",
}


def _safe_label(value):
    text = str(value)
    return "".join(
        char if char.isprintable() else " "
        for char in text
    )[:240]


def format_backup_warning(warning):
    reason = WARNING_MESSAGES.get(
        warning.get("reason"),
        "Unbekannter Sicherungshinweis",
    )

    if warning.get("category") == "certificate":
        name = _safe_label(
            warning.get("name", "")
        )
        return f"Mumble – {name}: {reason}"

    config = _safe_label(
        warning.get("config", "")
    )

    field = _safe_label(
        warning.get("field", "")
    )

    return f"{config} / {field}: {reason}"


def format_backup_report(report):
    count = int(report.get("file_count", 0))
    size = int(report.get("encrypted_size", 0))

    lines = [
        "Die verschlüsselte Datensicherung wurde erstellt.",
        "",
        "Speicherort:",
        _safe_label(report.get("destination", "")),
        "",
        f"Archivbestandteile: {count}",
        f"Archivgröße: {size / 1024 / 1024:.2f} MiB",
        "Zello-Zugangsdaten: " + (
            "enthalten"
            if report.get("has_zello_credentials")
            else "nicht enthalten"
        ),
    ]

    if (
        report.get("zello_requested")
        and not report.get("has_zello_credentials")
    ):
        lines.extend([
            "",
            "Hinweis: Es waren keine gespeicherten "
            "Zello-Zugangsdaten vorhanden. "
            "Die übrige Datensicherung wurde erfolgreich erstellt.",
        ])

    warnings = report.get("warnings", [])

    if warnings:
        lines.extend([
            "",
            f"Hinweise ({len(warnings)}):",
        ])

        for warning in warnings[:20]:
            lines.append(
                "- " + format_backup_warning(warning)
            )

        if len(warnings) > 20:
            lines.append(
                f"Weitere Hinweise: {len(warnings) - 20}"
            )

        lines.extend([
            "",
            "Bitte beachten Sie die Hinweise. "
            "Nicht verfügbare Dateien sind nicht "
            "im Archiv enthalten.",
        ])

    lines.extend([
        "",
        "Bewahren Sie das Sicherungspasswort "
        "an einem sicheren Ort auf.",
    ])

    return "\n".join(lines)
