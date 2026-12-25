from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .domain import EntreeJournalAudit


class AuditFileStore:
    """Stockage append-only (JSONL) pour les entrées d'audit chaînées."""

    def __init__(self, fichier: Path) -> None:
        self.fichier = fichier
        self.fichier.parent.mkdir(parents=True, exist_ok=True)

    def ajouter(self, entree: EntreeJournalAudit) -> None:
        payload = asdict(entree)
        for cle, valeur in payload.items():
            if hasattr(valeur, "isoformat"):
                payload[cle] = valeur.isoformat()
            elif hasattr(valeur, "value"):
                payload[cle] = valeur.value
            elif not isinstance(valeur, (str, int, float, bool, type(None), dict, list)):
                payload[cle] = str(valeur)

        with self.fichier.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")