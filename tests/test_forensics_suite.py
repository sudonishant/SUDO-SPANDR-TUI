import csv
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console

from app import ForensicTUIState, build_full_layout
from core.ai_engine import (
    _normalize_openai_root,
    perform_offline_cognitive_nlp_analysis,
    request_online_llm_analysis,
)
from core.batch import export_batch_to_csv, scan_evidence_directory
from core.bsa_cert import generate_bsa_certificate_data
from core.forensics import (
    evaluate_authentication_matrix,
    evaluate_forensic_threat_matrix,
    extract_and_analyze_urls,
)
from core.parser import SAMPLE_RAW_EML, parse_email_evidence, parse_received_header
from core.pdf_gen import generate_bsa_pdf_bytes
from core.rule_gen import (
    export_threat_rules,
    generate_snort_rule,
    generate_stix_bundle,
    generate_yara_rule,
)


def test_auth_matrix_alignment_and_forged_pass_cannot_override_fail():
    headers = {
        "return-path": "<bounce@example.com>",
        "authentication-results": (
            "attacker.example; spf=pass dkim=pass dmarc=pass\n"
            "mx.victim.org; spf=fail; dkim=fail; dmarc=reject"
        ),
    }
    res = evaluate_authentication_matrix(headers, sender='"CEO" <user@example.com>')
    assert res["from_domain"] == "example.com"
    assert res["return_path_domain"] == "example.com"
    assert res["alignment"] == "ALIGNED"
    assert res["spf"]["status"] == "FAIL"
    assert res["dkim"]["status"] == "FAIL"
    assert res["dmarc"]["status"] == "REJECT"


def test_url_extraction_handles_malformed_ipv6_and_avoids_brand_false_positives():
    text = (
        "Broken: http://[::1/bad "
        "Official: https://cybercrime.gov.in/report "
        "Benign: https://backups.example.com/status "
        "Phish: https://xn--pypal-4ve.com/login"
    )
    urls = extract_and_analyze_urls(text)
    domains = {u["domain"]: u for u in urls}

    assert "cybercrime.gov.in" in domains
    assert not any("Brand impersonation" in f for f in domains["cybercrime.gov.in"]["flags"])

    assert "backups.example.com" in domains
    assert not any("Brand impersonation" in f for f in domains["backups.example.com"]["flags"])

    assert "xn--pypal-4ve.com" in domains
    assert any("Punycode" in f for f in domains["xn--pypal-4ve.com"]["flags"])
    assert any("Credential" in f for f in domains["xn--pypal-4ve.com"]["flags"])


def test_html_only_lure_detected_alongside_benign_plain_text():
    raw = (
        b'From: "Support" <support@example.com>\r\n'
        b"To: victim@example.com\r\n"
        b"Subject: Monthly Update\r\n"
        b'Content-Type: multipart/alternative; boundary="b1"\r\n\r\n'
        b"--b1\r\n"
        b"Content-Type: text/plain\r\n\r\n"
        b"Hello, see attached update.\r\n"
        b"--b1\r\n"
        b"Content-Type: text/html\r\n\r\n"
        b"<html><body>URGENT: Wire transfer required immediately! Verify your account and enter your otp.</body></html>\r\n"
        b"--b1--\r\n"
    )
    ev = parse_email_evidence(raw)
    threat = evaluate_forensic_threat_matrix(ev)
    categories = {s["category"] for s in threat["signals"]}
    assert "BEC_FINANCIAL" in categories
    assert "CREDENTIAL_HARVESTING" in categories

    ai = perform_offline_cognitive_nlp_analysis(ev, threat)
    assert any("Urgency" in v["trigger"] for v in ai["psychological_triggers"])


def test_received_header_ip_and_naive_datetime_utc():
    hdr = "from mail.example.com ([2001:db8::1]) by mx.target.org with ESMTP [1234]; Mon, 31 Aug 2026 14:10:00"
    parsed = parse_received_header(hdr)
    assert parsed["ip"] == "2001:db8::1"
    assert parsed["datetime"].endswith("+00:00")

    hdr_no_ip = "from mail.example.com by mx.target.org with ESMTP [cafe]; Mon, 31 Aug 2026 14:10:00 +0000"
    parsed2 = parse_received_header(hdr_no_ip)
    assert parsed2["ip"] == ""


def test_pdf_gen_handles_non_latin1_and_full_sha512():
    ev = parse_email_evidence(SAMPLE_RAW_EML)
    ev["meta"]["subject"] = "⚠️ अलर्ट: Urgent Verification — 测试"
    ev["meta"]["from"] = '"अधिकारी" <officer@example.com>'
    cert_data = generate_bsa_certificate_data(
        ev,
        officer_name="Inspector शर्मा",
        agency_name="Cyber Cell — दिल्ली",
    )
    pdf_bytes = generate_bsa_pdf_bytes(cert_data)
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"%%EOF" in pdf_bytes
    assert ev["sha512"][:64].encode("latin-1") in pdf_bytes
    assert ev["sha512"][64:].encode("latin-1") in pdf_bytes


def test_rule_gen_escapes_special_chars_and_returns_expected_keys(tmp_path: Path):
    ev = parse_email_evidence(SAMPLE_RAW_EML)
    ev["meta"]["subject"] = 'Test "Subject"; msg:"evil": \nline2'
    ev["meta"]["from"] = "attacker'OR'1'='1\"@evil.com"
    ev["attachments"][0]["filename"] = 'evil"name.exe'
    threat = evaluate_forensic_threat_matrix(ev)

    yara = generate_yara_rule(ev, threat)
    assert 'evil\\"name.exe' in yara
    assert "\nline2" not in yara

    snort = generate_snort_rule(ev, threat)
    assert '\\"' in snort
    assert "\\;" in snort

    stix = generate_stix_bundle(ev, threat)
    pattern = stix["objects"][0]["pattern"]
    assert "\\'OR\\'1\\'=\\'1" in pattern

    exported = export_threat_rules(ev, threat, output_dir=tmp_path)
    assert set(exported.keys()) == {"yara", "snort", "stix"}
    assert Path(exported["yara"]).exists()
    assert Path(exported["snort"]).exists()
    assert Path(exported["stix"]).exists()


def test_batch_csv_formula_neutralization_and_missing_dir(tmp_path: Path):
    err = scan_evidence_directory(tmp_path / "does_not_exist")
    assert "error" in err

    csv_file = tmp_path / "out.csv"
    export_batch_to_csv(
        {
            "results": [
                {
                    "filename": "=CMD|'/C calc'!A0",
                    "risk_score": 10,
                    "verdict": "+1+1",
                    "subject": "@SUM(1,2)",
                    "sender": "-attacker@evil.com",
                    "spf": "NONE",
                    "dkim": "NONE",
                    "dmarc": "NONE",
                    "attachments_count": 0,
                    "urls_count": 0,
                    "top_signal": "None",
                    "sha256": "abc",
                    "size_bytes": 100,
                    "filepath": "/tmp/a.eml",
                }
            ]
        },
        csv_file,
    )
    with open(csv_file, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["filename"].startswith("'=")
    assert rows[0]["verdict"].startswith("'+")
    assert rows[0]["subject"].startswith("'@")
    assert rows[0]["sender"].startswith("'-")


def test_ai_engine_airgap_fail_closed_and_endpoint_normalization(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-dummy")
    ev = parse_email_evidence(SAMPLE_RAW_EML)
    threat = evaluate_forensic_threat_matrix(ev)
    res = request_online_llm_analysis(ev, threat)
    assert "Offline" in res["engine"]
    assert _normalize_openai_root("http://localhost:8080/v1/") == "http://localhost:8080"
    assert _normalize_openai_root("http://localhost:8080") == "http://localhost:8080"


def test_tui_escapes_rich_markup_and_avoids_fake_telemetry():
    clean_eml = (
        b"From: [/red] <alice@example.com>\r\n"
        b"To: <bob@example.com>\r\n"
        b"Return-Path: <alice@example.com>\r\n"
        b"Subject: [/bold] Hello World\r\n"
        b"Date: Mon, 31 Aug 2026 14:10:00 +0000\r\n\r\n"
        b"Just a normal message without attachments or received hops.\r\n"
    )
    ev = parse_email_evidence(clean_eml, filename="[/red]clean.eml")
    state = ForensicTUIState(ev, evidence_path="[/red]clean.eml")

    con = Console(record=True, width=140)
    for tab in range(1, 9):
        state.active_tab = tab
        layout = build_full_layout(state)
        con.print(layout)

    rendered = con.export_text()
    assert "Invoice_Q3_Approved.pdf.exe" not in rendered
    assert "185.220.101.5" not in rendered
    assert "SUSPICIOUS_DOUBLE_EXTENSION_DETECTED" not in rendered


def test_cli_edge_cases():
    repo = Path(__file__).resolve().parent.parent

    # --help
    r_help = subprocess.run([sys.executable, "app.py", "--help"], cwd=repo, capture_output=True, text=True)
    assert r_help.returncode == 0

    # missing positional file should fail, not load mock
    r_miss = subprocess.run([sys.executable, "app.py", "nonexistent_file_12345.eml"], cwd=repo, capture_output=True, text=True)
    assert r_miss.returncode != 0

    # --ai --stdin
    r_ai = subprocess.run(
        [sys.executable, "app.py", "--ai", "--stdin"],
        cwd=repo,
        input=SAMPLE_RAW_EML,
        capture_output=True,
    )
    assert r_ai.returncode == 0
    assert b"CatBERT NLP Forensic Analysis Result" in r_ai.stdout

    # --stdin non-TTY
    r_stdin = subprocess.run(
        [sys.executable, "app.py", "--stdin"],
        cwd=repo,
        input=SAMPLE_RAW_EML,
        capture_output=True,
    )
    assert r_stdin.returncode == 0
    assert b"EXECUTIVE INCIDENT SUMMARY" in r_stdin.stdout
