from __future__ import annotations

import email
import imaplib
import os
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4

from app.modules.tenancy_mandates.ingestion_ia import PipelineIngestionIA, ResultatIngestion

EXTENSIONS_AUTORISEES = {".pdf", ".jpg", ".jpeg", ".png", ".webp"}
MIME_PAR_EXT = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


@dataclass(frozen=True)
class PieceJointeMail:
    nom_fichier: str
    mime_type: str
    contenu_bytes: bytes


@dataclass(frozen=True)
class MessageMailBrut:
    message_id: str
    uid: str | None
    sujet: str
    expediteur: str
    corps_texte: str
    pieces_jointes: tuple[PieceJointeMail, ...]


class ClientMailLecture(Protocol):
    def recuperer_nouveaux_messages(
        self,
        *,
        hote: str,
        port: int,
        dossier: str,
        utilisateur: str,
        mot_de_passe: str,
        dernier_uid: str | None,
    ) -> list[MessageMailBrut]: ...


class ClientImapStdlib:
    """Adaptateur IMAP SSL standard (sans dépendance externe)."""

    def recuperer_nouveaux_messages(
        self,
        *,
        hote: str,
        port: int,
        dossier: str,
        utilisateur: str,
        mot_de_passe: str,
        dernier_uid: str | None,
    ) -> list[MessageMailBrut]:
        messages: list[MessageMailBrut] = []
        client = imaplib.IMAP4_SSL(hote, port)
        try:
            client.login(utilisateur, mot_de_passe)
            statut, _ = client.select(dossier, readonly=True)
            if statut != "OK":
                return messages

            critere = f"UID {int(dernier_uid) + 1}:*" if (dernier_uid and dernier_uid.isdigit()) else "ALL"
            typ, data = client.uid("search", None, critere)
            if typ != "OK" or not data or not data[0]:
                return messages

            uids = [u.decode("ascii", errors="ignore") for u in data[0].split() if u]
            for uid in uids:
                if dernier_uid and uid == dernier_uid:
                    continue
                typ_fetch, msg_data = client.uid("fetch", uid, "(RFC822)")
                if typ_fetch != "OK" or not msg_data:
                    continue
                raw_bytes = b""
                for item in msg_data:
                    if isinstance(item, tuple) and len(item) > 1:
                        raw_bytes = item[1]
                        break
                if not raw_bytes:
                    continue
                parsed = email.message_from_bytes(raw_bytes)
                messages.append(_parser_message_email(parsed, uid=uid))
        finally:
            try:
                client.logout()
            except Exception:
                pass
        return messages


def _decoder_header(valeur: str | None) -> str:
    if not valeur:
        return ""
    parties = email.header.decode_header(valeur)
    morceaux: list[str] = []
    for data, charset in parties:
        if isinstance(data, bytes):
            morceaux.append(data.decode(charset or "utf-8", errors="replace"))
        else:
            morceaux.append(str(data))
    return "".join(morceaux).strip()


def _parser_message_email(msg: Message, *, uid: str | None) -> MessageMailBrut:
    message_id = (_decoder_header(msg.get("Message-ID")) or f"uid-{uid or uuid4()}").strip()
    sujet = _decoder_header(msg.get("Subject"))
    expediteur = _decoder_header(msg.get("From"))

    corps_parties: list[str] = []
    pieces: list[PieceJointeMail] = []

    if msg.is_multipart():
        for part in msg.walk():
            disposition = (part.get("Content-Disposition") or "").lower()
            ctype = (part.get_content_type() or "application/octet-stream").lower()
            filename = _decoder_header(part.get_filename())

            if "attachment" in disposition or filename:
                ext = Path(filename).suffix.lower()
                if ext in EXTENSIONS_AUTORISEES:
                    payload = part.get_payload(decode=True) or b""
                    if payload:
                        pieces.append(
                            PieceJointeMail(
                                nom_fichier=filename,
                                mime_type=MIME_PAR_EXT.get(ext, ctype),
                                contenu_bytes=payload,
                            )
                        )
            elif ctype == "text/plain" and "attachment" not in disposition:
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    corps_parties.append(payload.decode(charset, errors="replace"))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            corps_parties.append(payload.decode(charset, errors="replace"))

    return MessageMailBrut(
        message_id=message_id,
        uid=uid,
        sujet=sujet,
        expediteur=expediteur,
        corps_texte="\n".join(corps_parties)[:4000],
        pieces_jointes=tuple(pieces),
    )


@dataclass
class RapportSynchroMail:
    boite_id: UUID
    messages_lus: int
    messages_ignores_doublon: int
    pieces_ingerees: int
    brouillards_crees: int
    erreurs: int
    resultats_pieces: list[ResultatIngestion]


class CollecteurMailIngestion:
    """Synchronise les boîtes mail actives vers PipelineIngestionIA (idempotent)."""

    def __init__(
        self,
        *,
        conn: Any,
        pipeline: PipelineIngestionIA,
        client_mail: ClientMailLecture | None = None,
    ) -> None:
        self.conn = conn
        self.pipeline = pipeline
        self.client_mail = client_mail or ClientImapStdlib()

    def synchroniser_boite(
        self,
        *,
        boite_id: UUID,
        acteur_id: UUID,
        periode_cible: str,
        mot_de_passe_override: str | None = None,
    ) -> RapportSynchroMail:
        row = self.conn.execute(
            """
            SELECT id, organization_id, fournisseur, adresse_email, hote_imap,
                   port_imap, dossier_imap, secret_env_var, actif, dernier_uid_traite
            FROM boites_mail_config
            WHERE id = %s
            """,
            (str(boite_id),),
        ).fetchone()
        if not row:
            raise LookupError(f"Boîte mail introuvable : {boite_id}")

        org_id = UUID(str(row[1]))
        fournisseur = str(row[2])
        adresse = str(row[3])
        hote = str(row[4] or "imap.gmail.com")
        port = int(row[5] or 993)
        dossier = str(row[6] or "INBOX")
        secret_env = str(row[7])
        actif = bool(row[8])
        dernier_uid = str(row[9]) if row[9] is not None else None

        if not actif:
            return RapportSynchroMail(boite_id, 0, 0, 0, 0, 0, [])

        mot_de_passe = mot_de_passe_override or os.environ.get(secret_env, "")
        if not mot_de_passe:
            raise RuntimeError(f"Secret mail manquant dans l'environnement : {secret_env}")

        messages = self.client_mail.recuperer_nouveaux_messages(
            hote=hote,
            port=port,
            dossier=dossier,
            utilisateur=adresse,
            mot_de_passe=mot_de_passe,
            dernier_uid=dernier_uid,
        )

        lus = 0
        ignores = 0
        ingerees = 0
        brouillards = 0
        erreurs = 0
        resultats: list[ResultatIngestion] = []
        max_uid = dernier_uid

        source_type = "MAIL_GMAIL" if fournisseur == "GMAIL" else "MAIL_IMAP"

        for msg in messages:
            deja = self.conn.execute(
                "SELECT 1 FROM mails_ingerees_log WHERE boite_id = %s AND message_id = %s",
                (str(boite_id), msg.message_id),
            ).fetchone()
            if deja:
                ignores += 1
                continue

            lus += 1
            if not msg.pieces_jointes:
                self.conn.execute(
                    """
                    INSERT INTO mails_ingerees_log (
                        id, organization_id, boite_id, message_id, uid_imap,
                        sujet, expediteur, nb_pieces_jointes, statut
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 0, 'IGNOREE_SANS_PJ')
                    """,
                    (
                        str(uuid4()),
                        str(org_id),
                        str(boite_id),
                        msg.message_id,
                        msg.uid,
                        msg.sujet[:512],
                        msg.expediteur[:255],
                    ),
                )
                if msg.uid:
                    max_uid = msg.uid
                continue

            nb_ok = 0
            try:
                for pj in msg.pieces_jointes:
                    texte_contexte = f"{msg.sujet}\n{msg.expediteur}\n{msg.corps_texte}".strip()
                    res = self.pipeline.ingerere_piece(
                        organization_id=org_id,
                        acteur_id=acteur_id,
                        source_type=source_type,
                        nom_fichier=pj.nom_fichier,
                        mime_type=pj.mime_type,
                        contenu_bytes=pj.contenu_bytes,
                        periode_cible=periode_cible,
                        source_ref=msg.message_id[:255],
                        texte_ocr=texte_contexte,
                        auto_creer_brouillard=True,
                    )
                    resultats.append(res)
                    ingerees += 1
                    if res.ecriture_brouillard_id is not None:
                        brouillards += 1
                    nb_ok += 1

                self.conn.execute(
                    """
                    INSERT INTO mails_ingerees_log (
                        id, organization_id, boite_id, message_id, uid_imap,
                        sujet, expediteur, nb_pieces_jointes, statut
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'TRAITE')
                    """,
                    (
                        str(uuid4()),
                        str(org_id),
                        str(boite_id),
                        msg.message_id,
                        msg.uid,
                        msg.sujet[:512],
                        msg.expediteur[:255],
                        nb_ok,
                    ),
                )
                if msg.uid:
                    max_uid = msg.uid
            except Exception as exc:
                erreurs += 1
                self.conn.execute(
                    """
                    INSERT INTO mails_ingerees_log (
                        id, organization_id, boite_id, message_id, uid_imap,
                        sujet, expediteur, nb_pieces_jointes, statut, erreur_detail
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'ERREUR', %s)
                    """,
                    (
                        str(uuid4()),
                        str(org_id),
                        str(boite_id),
                        msg.message_id,
                        msg.uid,
                        msg.sujet[:512],
                        msg.expediteur[:255],
                        nb_ok,
                        str(exc)[:2000],
                    ),
                )

        self.conn.execute(
            """
            UPDATE boites_mail_config
            SET dernier_uid_traite = %s, derniere_synchro_at = NOW()
            WHERE id = %s
            """,
            (max_uid, str(boite_id)),
        )

        return RapportSynchroMail(
            boite_id=boite_id,
            messages_lus=lus,
            messages_ignores_doublon=ignores,
            pieces_ingerees=ingerees,
            brouillards_crees=brouillards,
            erreurs=erreurs,
            resultats_pieces=resultats,
        )
