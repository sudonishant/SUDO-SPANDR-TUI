"""
RFC 5322 MIME Email Forensic Parser & Defect Analyzer
SUDO SPANDR TUI - SIH Problem Statement #26106
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import ipaddress
import re
from datetime import timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Tuple


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: List[str] = []

    def handle_data(self, data: str) -> None:
        clean = data.strip()
        if clean:
            self.parts.append(clean)

    def text(self) -> str:
        return " ".join(self.parts)


def strip_html(html_text: str) -> str:
    """Strips HTML tags, styles, and scripts cleanly for forensic analysis."""
    if not html_text:
        return ""
    cleaned = re.sub(r"<style[\s\S]*?</style>", " ", html_text, flags=re.IGNORECASE)
    cleaned = re.sub(r"<script[\s\S]*?</script>", " ", cleaned, flags=re.IGNORECASE)
    extractor = _HTMLTextExtractor()
    try:
        extractor.feed(cleaned)
        return extractor.text()
    except Exception:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cleaned)).strip()


def parse_received_header(received_str: str) -> Dict[str, Any]:
    """
    Parses an RFC 5322 Received header to extract:
    - From hop
    - By hop
    - IP address (IPv4 / IPv6)
    - Protocol (SMTP, ESMTP, SMTPS, HTTP, etc.)
    - Timestamp (epoch and ISO string)
    """
    received_str = re.sub(r"\s+", " ", received_str).strip()
    
    # Extract IP address (validate candidates with ipaddress to avoid bracketed timestamps)
    ip_addr = ""
    for cand in re.findall(r"\[(?:IPv6:)?([^\[\]\s]+)\]", received_str, re.IGNORECASE):
        try:
            ip_addr = str(ipaddress.ip_address(cand))
            break
        except ValueError:
            continue
    
    # Extract from
    from_match = re.search(r"\bfrom\s+([^\s;()]+)", received_str, re.IGNORECASE)
    from_host = from_match.group(1) if from_match else ""
    
    # Extract by
    by_match = re.search(r"\bby\s+([^\s;()]+)", received_str, re.IGNORECASE)
    by_host = by_match.group(1) if by_match else ""
    
    # Extract with protocol
    with_match = re.search(r"\bwith\s+([^\s;()]+)", received_str, re.IGNORECASE)
    with_proto = with_match.group(1) if with_match else "SMTP"
    
    # Extract timestamp after semicolon
    time_str = ""
    timestamp_dt = None
    if ";" in received_str:
        time_part = received_str.split(";")[-1].strip()
        time_str = time_part
        try:
            timestamp_dt = email.utils.parsedate_to_datetime(time_part)
            if timestamp_dt is not None and timestamp_dt.tzinfo is None:
                timestamp_dt = timestamp_dt.replace(tzinfo=timezone.utc)
        except Exception:
            timestamp_dt = None
            
    return {
        "raw": received_str,
        "from_host": from_host,
        "by_host": by_host,
        "ip": ip_addr,
        "protocol": with_proto,
        "time_str": time_str,
        "datetime": timestamp_dt.isoformat() if timestamp_dt else "",
        "epoch": timestamp_dt.timestamp() if timestamp_dt else 0.0,
    }


def parse_email_evidence(file_path_or_bytes: str | bytes | Path, filename: str = "") -> Dict[str, Any]:
    """
    Forensically parses an email file or raw bytes into a rich structured evidence dictionary.
    Computes cryptographic hashes and extracts all RFC artifacts.
    """
    raw_bytes: bytes
    target_filename = filename
    
    if isinstance(file_path_or_bytes, (str, Path)):
        p = Path(file_path_or_bytes)
        target_filename = target_filename or p.name
        with open(p, "rb") as f:
            raw_bytes = f.read()
    else:
        raw_bytes = bytes(file_path_or_bytes)
        target_filename = target_filename or "evidence.eml"

    # Compute Cryptographic Hashes
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    sha512 = hashlib.sha512(raw_bytes).hexdigest()
    md5 = hashlib.md5(raw_bytes).hexdigest()
    size_bytes = len(raw_bytes)

    parse_error = None
    defects: List[str] = []
    headers: Dict[str, str] = {}
    headers_list: List[Tuple[str, str]] = []
    received_hops: List[Dict[str, Any]] = []
    attachments: List[Dict[str, Any]] = []
    plain_parts: List[str] = []
    html_parts: List[str] = []
    meta = {
        "from": "",
        "to": "",
        "cc": "",
        "bcc": "",
        "subject": "",
        "date": "",
        "message_id": "",
        "return_path": "",
        "reply_to": "",
    }

    root_content_type = "message/rfc822"
    try:
        msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
        root_content_type = (msg.get_content_type() or "message/rfc822").lower()
        
        # Extract all headers preserving duplicates and case
        for k, v in msg.items():
            val_str = str(v or "")
            headers_list.append((k, val_str))
            k_lower = k.lower()
            if k_lower in headers:
                headers[k_lower] = f"{headers[k_lower]}\n{val_str}"
            else:
                headers[k_lower] = val_str
                
        # Parse standard metadata
        meta["from"] = str(msg.get("From") or "")
        meta["to"] = str(msg.get("To") or "")
        meta["cc"] = str(msg.get("Cc") or "")
        meta["bcc"] = str(msg.get("Bcc") or "")
        meta["subject"] = str(msg.get("Subject") or "")
        meta["date"] = str(msg.get("Date") or "")
        meta["message_id"] = str(msg.get("Message-ID") or "")
        meta["return_path"] = str(msg.get("Return-Path") or "")
        meta["reply_to"] = str(msg.get("Reply-To") or "")

        # Extract Received: headers (chronological hop sequence)
        raw_received_headers = msg.get_all("Received") or []
        for r_hdr in raw_received_headers:
            parsed_hop = parse_received_header(str(r_hdr))
            received_hops.append(parsed_hop)

        # Walk parts to extract body and attachments
        for part in msg.walk():
            disposition = (part.get_content_disposition() or "").lower()
            part_filename = part.get_filename()
            content_type = (part.get_content_type() or "").lower()
            
            # Check if attachment
            if part_filename or disposition == "attachment" or disposition == "inline" and part_filename:
                payload = part.get_payload(decode=True) or b""
                att_sha256 = hashlib.sha256(payload).hexdigest()
                att_md5 = hashlib.md5(payload).hexdigest()
                attachments.append({
                    "filename": part_filename or "unnamed_attachment.bin",
                    "content_type": content_type,
                    "size": len(payload),
                    "bytes": payload,
                    "sha256": att_sha256,
                    "md5": att_md5,
                    "disposition": disposition,
                })
                continue

            # Body extraction
            if content_type == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    try:
                        text_str = payload.decode(charset, errors="replace")
                    except Exception:
                        text_str = payload.decode("utf-8", errors="replace")
                    plain_parts.append(text_str)
            elif content_type == "text/html":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    try:
                        html_str = payload.decode(charset, errors="replace")
                    except Exception:
                        html_str = payload.decode("utf-8", errors="replace")
                    html_parts.append(html_str)

        # Collect defects
        for d in getattr(msg, "defects", []):
            defects.append(f"{d.__class__.__name__}: {str(d)}")

    except Exception as e:
        parse_error = str(e)

    # Build primary body
    body_plain = "\n\n".join(plain_parts).strip()
    raw_html = "\n\n".join(html_parts).strip()
    if not body_plain and raw_html:
        body_plain = strip_html(raw_html)

    return {
        "filename": target_filename,
        "content_type": root_content_type,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "sha512": sha512,
        "md5": md5,
        "meta": meta,
        "body": body_plain,
        "html_body": raw_html,
        "headers": headers,
        "headers_list": headers_list,
        "received_hops": received_hops,
        "attachments": attachments,
        "defects": defects,
        "parse_error": parse_error,
        "raw_bytes": raw_bytes,
    }


SAMPLE_RAW_EML = b"""From: "CEO" <urgent@lookalike-corp.in>
To: <investigator@target.gov.in>
Subject: URGENT: Action required immediately - Account Access Restricted
Date: Mon, 31 Aug 2026 14:10:00 +0530
Message-ID: <20260831141000.spoofed.0091@lookalike-corp.in>
Return-Path: <bounce-handler@attacker-server.ru>
Authentication-Results: mx.target.gov.in; spf=fail (domain does not designate 185.220.101.5); dkim=fail; dmarc=reject
Received: from mail-relay.target.gov.in (mail-relay.target.gov.in [10.20.30.1]) by mx.target.gov.in with ESMTP; Mon, 31 Aug 2026 14:10:12 +0530
Received: from attacker-relay.vps (attacker-relay.vps [194.165.16.2]) by mail-relay.target.gov.in with ESMTP; Mon, 31 Aug 2026 14:10:05 +0530
Received: from tor-exit-node.cn (tor-exit-node.cn [185.220.101.5]) by attacker-relay.vps with SMTP; Mon, 31 Aug 2026 14:10:00 +0530
Content-Type: multipart/mixed; boundary="====BOUNDARY_FORENSIC===="

--====BOUNDARY_FORENSIC====
Content-Type: text/plain; charset="utf-8"

URGENT NOTICE FROM EXECUTIVE CYBER SECURITY DIVISION:
Your official corporate net-banking credentials have been flagged for unauthorized access from an unrecognized IP in Moscow.
To avoid immediate permanent account suspension and legal penalty, you are required to verify your password and 2FA code immediately.

Please click the secure authorization link below within 24 hours:
https://lookalike-corp.in/login/verify-credentials?user=admin

Failure to comply will result in an immediate freeze of all wire transfers and legal notice.
Bank of Baroda Security Operations

--====BOUNDARY_FORENSIC====
Content-Type: application/octet-stream; name="Invoice_Q3_Approved.pdf.exe"
Content-Disposition: attachment; filename="Invoice_Q3_Approved.pdf.exe"
Content-Transfer-Encoding: base64

TVqQAAMAAAAEAAAA//8AALgAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAA2AAAAA4fug4AtAnNIbgBTM0hVGhpcyBwcm9ncmFtIGNhbm5vdCBiZSBydW4gaW4gRE9TIG1v
ZGUuDQ0KJAAAAAAAAABQRQAATAEDAAAAAAAAAAAAAAAAAAAAAAAA
--====BOUNDARY_FORENSIC====--
"""
