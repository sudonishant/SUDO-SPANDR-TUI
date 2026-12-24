#!/usr/bin/env python3
"""
SUDO SPANDR TUI (Terminal User Interface Forensic Suite) v2.4
AICTE - Smart India Hackathon 2026 | Problem Statement #26106
Team SUDO SPANDR — 100% Offline & Air-Gap Ready Email Forensic Workstation
"""
from __future__ import annotations

import argparse
import os
import select
import sys
import termios
import tty
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from rich.align import Align
from rich.box import ROUNDED, SIMPLE, SIMPLE_HEAVY
from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.markup import escape as markup_escape
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from core.ai_engine import perform_offline_cognitive_nlp_analysis, query_local_llm
from core.batch import export_batch_to_csv, scan_evidence_directory
from core.bsa_cert import export_bsa_certificate, format_bsa_certificate_text, generate_bsa_certificate_data
from core.carver import (
    analyze_attachment_forensics,
    calculate_shannon_entropy,
    generate_hex_dump,
    get_entropy_spectrum_bars,
)
from core.forensics import analyze_relay_hops, evaluate_forensic_threat_matrix
from core.parser import SAMPLE_RAW_EML, parse_email_evidence
from core.rule_gen import export_threat_rules, generate_snort_rule, generate_yara_rule

console = Console()


class EvidenceItem:
    """Represents a selectable evidence file with metadata."""
    def __init__(self, name: str, path: str, size_str: str, is_mock: bool = False):
        self.name = name
        self.path = path
        self.size_str = size_str
        self.is_mock = is_mock


class ForensicTUIState:
    """State manager for the interactive TUI application."""
    def __init__(self, evidence_data: Dict[str, Any], evidence_path: str = ""):
        self.evidence_path = evidence_path or evidence_data.get("filename", "evidence.eml")
        self.evidence = evidence_data
        self.threat = evaluate_forensic_threat_matrix(self.evidence)
        self.hops = analyze_relay_hops(self.evidence.get("received_hops", []))
        self.ai_review = perform_offline_cognitive_nlp_analysis(self.evidence, self.threat)
        self.active_tab = 1
        self.status_msg = "[bold green]✔ Forensic Workstation Ready.[/bold green] Mode: [bold cyan]OFFLINE AIR-GAP[/bold cyan] ── Press [bold yellow][SPACE][/bold yellow] for 1-Click Auto-Audit."
        self.hex_offset = 0
        self.batch_data: Optional[Dict[str, Any]] = None
        self.case_id = f"CS-CASE-{datetime.now().strftime('%Y%m%d')}-{self.evidence.get('sha256', '0000')[:6].upper()}"
        
        # Scan files in directory and parent folder
        self.directory = os.path.dirname(self.evidence_path) or "./"
        self.evidence_items: List[EvidenceItem] = self._discover_evidence_items()
        self.selected_file_idx: int = 0
        
        # Select active item if present
        for idx, item in enumerate(self.evidence_items):
            if item.path == str(self.evidence_path) or item.name == Path(self.evidence_path).name:
                self.selected_file_idx = idx
                break

    def _discover_evidence_items(self) -> List[EvidenceItem]:
        """Discovers real evidence files in current and parent directory, plus case studies."""
        items: List[EvidenceItem] = []
        seen_paths = set()

        # Check current folder and parent folder
        search_dirs = [self.directory, os.path.abspath(os.path.join(self.directory, ".."))]
        for d in search_dirs:
            if os.path.isdir(d):
                try:
                    for f in sorted(os.listdir(d)):
                        if f.lower().endswith(('.eml', '.msg', '.pst', '.mbox')):
                            full_p = os.path.abspath(os.path.join(d, f))
                            if full_p not in seen_paths:
                                seen_paths.add(full_p)
                                try:
                                    sz = os.path.getsize(full_p) / 1024.0
                                    sz_text = f"{sz:.1f} KB"
                                except Exception:
                                    sz_text = "N/A"
                                items.append(EvidenceItem(name=f, path=full_p, size_str=sz_text, is_mock=False))
                except Exception:
                    pass

        # Add mock attack samples for instant demonstration if fewer than 4 files
        if len(items) < 2:
            items.append(EvidenceItem(name="urgent_wf.msg (Mock BEC)", path="mock:urgent_wf.msg", size_str="2.4 KB", is_mock=True))
            items.append(EvidenceItem(name="bank_phish_lure.eml", path="mock:bank_phish_lure.eml", size_str="4.1 KB", is_mock=True))
            items.append(EvidenceItem(name="invoice_trojan.pdf.exe", path="mock:invoice_trojan.pdf.exe", size_str="8.2 KB", is_mock=True))

        return items

    def reload_file(self, file_path: str | Path):
        """Loads and processes a new evidence file."""
        try:
            if str(file_path).startswith("mock:"):
                self.evidence = parse_email_evidence(SAMPLE_RAW_EML, filename=str(file_path).replace("mock:", ""))
            else:
                self.evidence = parse_email_evidence(file_path)
            
            self.evidence_path = str(file_path)
            self.threat = evaluate_forensic_threat_matrix(self.evidence)
            self.hops = analyze_relay_hops(self.evidence.get("received_hops", []))
            self.ai_review = perform_offline_cognitive_nlp_analysis(self.evidence, self.threat)
            self.case_id = f"CS-CASE-{datetime.now().strftime('%Y%m%d')}-{self.evidence.get('sha256', '0000')[:6].upper()}"
            self.hex_offset = 0
            
            fname = markup_escape(Path(str(file_path)).name)
            self.status_msg = f"[bold green]✔ Ingested: {fname} | Cryptographic Hash Locked[/bold green]"
        except Exception as e:
            self.status_msg = f"[bold red]✖ Error reading evidence: {markup_escape(str(e))}[/bold red]"

    def move_file_selection(self, delta: int):
        """Moves highlighted file in directory browser."""
        if not self.evidence_items:
            return
        self.selected_file_idx = (self.selected_file_idx + delta) % len(self.evidence_items)
        sel = self.evidence_items[self.selected_file_idx]
        self.status_msg = f"[dim]Selected: {markup_escape(sel.name)} ({sel.size_str}) ── Press [bold cyan][Enter][/bold cyan] to load.[/dim]"

    def load_selected_file(self):
        """Loads the currently highlighted file from the directory tree."""
        if not self.evidence_items:
            return
        target = self.evidence_items[self.selected_file_idx]
        if target.is_mock:
            self.reload_file(target.path)
        elif os.path.exists(target.path):
            self.reload_file(target.path)
        else:
            self.status_msg = f"[bold red]✖ File not found on disk: {markup_escape(str(target.path))}[/bold red]"

    def next_tab(self):
        """Switches to the next view tab."""
        self.active_tab = (self.active_tab % 8) + 1
        self.status_msg = f"[dim]Switched to View {self.active_tab}.[/dim]"

    def prev_tab(self):
        """Switches to the previous view tab."""
        self.active_tab = (self.active_tab - 2) % 8 + 1
        self.status_msg = f"[dim]Switched to View {self.active_tab}.[/dim]"

    def run_auto_audit(self):
        """
        1-Click Full Forensic Auto-Audit:
        Refreshes AI analysis, generates court-ready Section 63 BSA PDF certificate,
        and generates YARA threat rules.
        """
        self.status_msg = "[bold yellow]⏳ Running Complete Forensic Auto-Audit Pipeline...[/bold yellow]"
        # 1. Threat matrix & AI
        self.ai_review = perform_offline_cognitive_nlp_analysis(self.evidence, self.threat)
        # 2. Section 63 BSA PDF certificate
        res_cert = export_bsa_certificate(self.evidence, output_dir="./forensic_exports", case_id=self.case_id)
        pdf_name = Path(res_cert.get('pdf_path', 'cert.pdf')).name
        # 3. YARA & Snort rules
        export_threat_rules(self.evidence, self.threat, output_dir="./forensic_exports")
        
        score = self.threat.get('risk_score', 0)
        self.status_msg = (
            f"[bold green]✔ Auto-Audit Complete![/bold green] "
            f"Threat: [bold red]{score}/100[/bold red] │ "
            f"Court PDF: [bold cyan]{pdf_name}[/bold cyan] │ "
            f"YARA Rules Saved!"
        )

    def refresh_ai(self):
        """Refreshes or runs offline AI analysis (100% air-gap safe)."""
        self.status_msg = "[yellow]Running CatBERT Cognitive Intent Inference (Offline)...[/yellow]"
        self.ai_review = perform_offline_cognitive_nlp_analysis(self.evidence, self.threat)
        self.status_msg = "[bold green]✔ CatBERT NLP Intent Analysis Complete (Offline).[/bold green]"
        self.active_tab = 3

    def export_fir_draft(self):
        """Generates and saves a Police FIR complaint draft using offline forensic reasoning."""
        meta = self.evidence.get("meta", {})
        prompt = (
            f"Draft a Police FIR complaint for {self.evidence.get('filename', 'evidence.eml')} "
            f"from {meta.get('from', '')} subject {meta.get('subject', '')}"
        )
        fir_text = query_local_llm(prompt, engine_type="embedded")
        out_dir = Path("./forensic_exports")
        out_dir.mkdir(parents=True, exist_ok=True)
        sha_short = self.evidence.get("sha256", "evidence")[:12]
        fir_file = out_dir / f"FIR_DRAFT_{sha_short}.txt"
        fir_file.write_text(fir_text, encoding="utf-8")
        self.status_msg = f"[bold green]✔ Police FIR Draft saved: {markup_escape(fir_file.name)}[/bold green]"

    def run_batch_scan(self, dir_path: str | Path):
        """Executes a batch triage scan on an evidence folder."""
        self.status_msg = f"[yellow]Auditing evidence directory: {markup_escape(str(dir_path))}...[/yellow]"
        self.batch_data = scan_evidence_directory(dir_path)
        if self.batch_data.get("error"):
            self.status_msg = f"[bold red]✖ {markup_escape(str(self.batch_data['error']))}[/bold red]"
        else:
            cnt = self.batch_data["stats"]["total_files"]
            self.status_msg = f"[bold green]✔ Batch audit complete: {cnt} evidence files analyzed.[/bold green]"
            self.active_tab = 6


def make_threat_meter(score: int, width: int = 18) -> str:
    """Generates a clean ASCII threat meter."""
    filled = int((score / 100) * width)
    unfilled = width - filled
    color = "bright_red" if score >= 75 else "yellow" if score >= 45 else "green"
    return f"[{color}]{'█' * filled}[/{color}][dim]{'░' * unfilled}[/dim]"


def render_header(state: ForensicTUIState) -> Panel:
    """Renders top header banner with offline triage status."""
    time_str = datetime.now().strftime("%I:%M:%S %p")
    risk_score = state.threat.get("risk_score", 0)
    score_color = "bright_red" if risk_score >= 75 else "yellow" if risk_score >= 45 else "green"
    badge = f"[{score_color}]THREAT SCORE: {risk_score}/100[/{score_color}]"

    title_text = Text.from_markup(
        f"[bold bright_magenta]SUDO SPANDR FORENSIC TUI v2.4[/bold bright_magenta] [dim]───[/dim] "
        f"[bold bright_cyan]AICTE SIH #26106[/bold bright_cyan] [dim]───[/dim] "
        f"[yellow]Mode: OFFLINE AIR-GAP TRIAGE[/yellow]   "
        f"{badge}   [dim][{time_str}][/dim]"
    )
    return Panel(title_text, box=ROUNDED, border_style="cyan", padding=(0, 1))


def render_navigation_bar(active_tab: int) -> Panel:
    """Renders the top function keys / tabs navigation bar."""
    tabs = [
        (1, "[1] 4-Panel Deck"),
        (2, "[2] Hop Map"),
        (3, "[3] CatBERT AI"),
        (4, "[4] Hex Carver"),
        (5, "[5] BSA-63 PDF"),
        (6, "[6] Batch Queue"),
        (7, "[7] YARA Rules"),
        (8, "[8] Summary & Help"),
    ]
    parts: List[str] = []
    for num, label in tabs:
        if num == active_tab:
            parts.append(f"[bold black on bright_cyan] {label} [/bold black on bright_cyan]")
        else:
            parts.append(f"[dim white] {label} [/dim white]")

    tab_markup = " │ ".join(parts)
    return Panel(Align.center(Text.from_markup(tab_markup)), box=ROUNDED, border_style="blue", padding=(0, 0))


# ==============================================================================
# TAB 1: 4-PANEL UNIFIED COMMAND DECK
# ==============================================================================
def render_tab_1_command_deck(state: ForensicTUIState) -> Layout:
    """
    Renders the classic 4-Panel Forensic Workstation Layout:
    ┌─────────────────────────┬──────────────────────────────────────────┐
    │ 📁 EVIDENCE BROWSER     │ 🔍 FORENSIC INSPECTION & REASONING PANEL │
    ├─────────────────────────┼──────────────────────────────────────────┤
    │ 🌐 HOP RELAY CHAIN      │ 🔬 ATTACHMENT CARVER & ENTROPY SPEEDO    │
    └─────────────────────────┴──────────────────────────────────────────┘
    """
    layout = Layout()
    layout.split_row(
        Layout(name="left_column", ratio=2),
        Layout(name="right_column", ratio=3),
    )
    layout["left_column"].split(
        Layout(name="p1_browser", ratio=1),
        Layout(name="p3_hops", ratio=1),
    )
    layout["right_column"].split(
        Layout(name="p2_inspection", ratio=1),
        Layout(name="p4_carver", ratio=1),
    )

    # --------------------------------------------------------------------------
    # Panel 1: 📁 EVIDENCE BROWSER (Directory Tree with Active Cursor)
    # --------------------------------------------------------------------------
    tree = Tree(f"[bold yellow]📁 /evidence/seized_cases/[/bold yellow]")
    
    for idx, item in enumerate(state.evidence_items[:6]):
        is_highlighted = (idx == state.selected_file_idx)
        is_currently_loaded = (item.path == str(state.evidence_path) or item.name == Path(str(state.evidence_path)).name)
        
        if is_currently_loaded:
            cursor = "[bold green]▶ [/bold green]"
            style = "bold bright_cyan underline" if is_highlighted else "bold bright_cyan"
            tag = "[green](LOADED)[/green]"
        else:
            cursor = "[bold yellow]→ [/bold yellow]" if is_highlighted else "  "
            style = "bold yellow" if is_highlighted else "white"
            tag = f"[dim]({item.size_str})[/dim]"
            
        tree.add(f"{cursor}[{style}]{markup_escape(item.name)}[/{style}] {tag}")

    p1_content = Group(
        tree,
        Text(""),
        Text.from_markup("[dim]• [bold cyan]↑ / ↓[/bold cyan] Select File  │  [bold cyan][Enter][/bold cyan] Load Into Workstation[/dim]"),
        Text.from_markup("[dim]• Press [bold yellow][SPACE][/bold yellow] for 1-Click Complete Auto-Audit.[/dim]"),
    )
    layout["left_column"]["p1_browser"].update(Panel(
        p1_content,
        title="[bold cyan]📁 EVIDENCE BROWSER[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    # --------------------------------------------------------------------------
    # Panel 2: 🔍 FORENSIC INSPECTION & REASONING PANEL
    # --------------------------------------------------------------------------
    meta = state.evidence.get("meta", {})
    sha256 = state.evidence.get("sha256", "0000000000000000")
    threat = state.threat
    auth = threat.get("auth_matrix", {})
    ai = state.ai_review
    
    spf_st = auth.get("spf", {}).get("status", "NONE")
    dkim_st = auth.get("dkim", {}).get("status", "NONE")
    dmarc_st = auth.get("dmarc", {}).get("status", "NONE")

    spf_color = "green" if spf_st == "PASS" else "red"
    dkim_color = "green" if dkim_st == "PASS" else "red"
    dmarc_color = "green" if dmarc_st == "PASS" else "red"

    p2_table = Table(expand=True, box=None, padding=(0, 1))
    p2_table.add_column("Indicator", style="bold cyan", width=16)
    p2_table.add_column("Forensic Artifact", style="white")

    p2_table.add_row("• Case SHA-256", f"[bold green]{sha256[:18]}...{sha256[-8:]}[/bold green]")
    p2_table.add_row("• From Header", f"[bold white]{markup_escape(str(meta.get('from') or 'N/A'))}[/bold white]")
    p2_table.add_row("• Return-Path", f"[yellow]{markup_escape(str(meta.get('return_path') or 'N/A'))}[/yellow]")
    p2_table.add_row("• SPF / DKIM", f"[{spf_color}]SPF: {spf_st}[/{spf_color}] | [{dkim_color}]DKIM: {dkim_st}[/{dkim_color}] | [{dmarc_color}]DMARC: {dmarc_st}[/{dmarc_color}]")
    p2_table.add_row("• CatBERT AI", f"[bold red]{ai.get('confidence_percent', 0)}% {markup_escape(str(ai.get('attack_vector', 'Unknown')))}[/bold red]")
    p2_table.add_row("• Subject", f"[white]{markup_escape(str(meta.get('subject') or 'N/A')[:45])}[/white]")

    layout["right_column"]["p2_inspection"].update(Panel(
        p2_table,
        title="[bold cyan]🔍 FORENSIC INSPECTION & REASONING PANEL[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    # --------------------------------------------------------------------------
    # Panel 3: 🌐 HOP RELAY CHAIN
    # --------------------------------------------------------------------------
    hops_table = Table(expand=True, box=SIMPLE)
    hops_table.add_column("Hop", style="bold cyan", width=7)
    hops_table.add_column("Relay IP", style="bold white", width=15)
    hops_table.add_column("Classification / Node", style="magenta")

    if state.hops:
        for h in state.hops[:3]:
            ip_color = "red" if "Tor" in h["isp_label"] or ("PRIVATE" not in h["ip_type"] and h["is_private"] is False) else "green"
            hops_table.add_row(
                f"[Hop {h['hop_number']}]",
                f"[{ip_color}]{markup_escape(str(h['ip']))}[/{ip_color}]",
                f"{markup_escape(str(h['isp_label']))} [green]({markup_escape(str(h['delta']))})[/green]",
            )
    else:
        hops_table.add_row("-", "None", "[dim]No Received relay headers present[/dim]")

    layout["left_column"]["p3_hops"].update(Panel(
        hops_table,
        title="[bold cyan]🌐 HOP RELAY CHAIN[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    # --------------------------------------------------------------------------
    # Panel 4: 🔬 ATTACHMENT CARVER & ENTROPY SPEEDOMETER
    # --------------------------------------------------------------------------
    attachments = state.evidence.get("attachments", [])
    raw_bytes = state.evidence.get("raw_bytes", b"")
    
    if attachments:
        att = attachments[0]
        att_forensics = analyze_attachment_forensics(att)
        fname = att.get("filename", "unnamed.bin")
        magic = att_forensics.get("magic_type", "UNKNOWN")
        ent = att_forensics.get("entropy", 0.0)
        target_bytes = att.get("bytes", b"")
    else:
        fname = "No Attachments"
        magic = "RFC 5322 Body Only"
        ent = calculate_shannon_entropy(raw_bytes)
        target_bytes = raw_bytes

    ent_color = "red" if ent >= 7.2 else "yellow" if ent >= 5.0 else "green"
    ent_tag = "[MALWARE SHELLCODE PACKED]" if ent >= 7.2 else "[STANDARD]"
    signals = state.threat.get("signals", [])
    top_signal = signals[0].get("category", "THREAT_SIGNAL") if signals else "CLEAN (No Threat Signals)"
    sig_color = "bold red" if signals else "bold green"

    p4_table = Table(expand=True, box=None, padding=(0, 1))
    p4_table.add_column("Metric", style="bold cyan", width=16)
    p4_table.add_column("Carved Telemetry", style="white")

    p4_table.add_row("• File Name", f"[bold yellow]{markup_escape(str(fname))}[/bold yellow]")
    p4_table.add_row("• Magic Bytes", f"[cyan]{markup_escape(str(magic))}[/cyan]")
    p4_table.add_row("• Shannon Ent.", f"[{ent_color}]{ent} / 8.00 {ent_tag}[/{ent_color}]")
    p4_table.add_row("• Threat Rule", f"[{sig_color}]{markup_escape(str(top_signal))}[/{sig_color}]")
    p4_table.add_row("• Spectrum Meter", get_entropy_spectrum_bars(target_bytes, num_blocks=22))

    layout["right_column"]["p4_carver"].update(Panel(
        p4_table,
        title="[bold cyan]🔬 ATTACHMENT CARVER & ENTROPY SPEEDOMETER[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    return layout


# ==============================================================================
# TAB 2: HOP RELAY MAP & TIMELINE
# ==============================================================================
def render_tab_2_hops(state: ForensicTUIState) -> Layout:
    """Tab 2: Deep Chronological Relay Hop Timeline & IP Analysis."""
    layout = Layout()
    layout.split_row(
        Layout(name="headers", ratio=3),
        Layout(name="hops", ratio=3),
    )

    headers_table = Table(expand=True, box=SIMPLE)
    headers_table.add_column("Header", style="bold cyan", width=20)
    headers_table.add_column("Value", style="white")

    for k, v in state.evidence.get("headers_list", [])[:20]:
        headers_table.add_row(Text(str(k)), Text(v[:70] + ("..." if len(v) > 70 else "")))

    layout["headers"].update(Panel(
        headers_table,
        title="[bold cyan]RFC 5322 HEADERS DISASSEMBLER[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    hops_table = Table(expand=True, box=ROUNDED)
    hops_table.add_column("#", justify="center", width=4)
    hops_table.add_column("Relay IP", style="bold white", width=16)
    hops_table.add_column("Latency Delta", style="green", width=14)
    hops_table.add_column("ISP / Network Classification", style="magenta")

    for h in state.hops:
        ip_color = "red" if "Tor" in h["isp_label"] else "green" if h["is_private"] else "white"
        hops_table.add_row(
            str(h["hop_number"]),
            f"[{ip_color}]{markup_escape(str(h['ip']))}[/{ip_color}]",
            Text(str(h["delta"])),
            Text(str(h["isp_label"])),
        )

    layout["hops"].update(Panel(
        Group(
            Text.from_markup("[bold yellow]Bottom-Up Chronological Transit (Originator → Destination):[/bold yellow]"),
            hops_table,
            Text.from_markup("\n[dim]Local MaxMind & ASN tables used for 100% offline geolocation tracing.[/dim]"),
        ),
        title="[bold cyan]RELAY HOP CHRONOLOGY[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    return layout


# ==============================================================================
# TAB 3: CatBERT NLP INTENT & COGNITIVE REASONING
# ==============================================================================
def render_tab_3_catbert(state: ForensicTUIState) -> Layout:
    """Tab 3: CatBERT NLP Inference & Psychological Coercion Analysis."""
    layout = Layout()
    layout.split_row(
        Layout(name="left", ratio=3),
        Layout(name="right", ratio=2),
    )

    ai = state.ai_review
    triggers = ai.get("psychological_triggers", [])
    mitigations = ai.get("mitigation_steps", [])

    left_items = [
        Text.from_markup(f"[bold cyan]NLP Model:[/bold cyan] [bold white]CatBERT ONNX Runtime (CPU Optimized, ~40ms)[/bold white]"),
        Text.from_markup(f"[bold cyan]Classified Intent:[/bold cyan] [bold yellow]{markup_escape(str(ai.get('attack_vector')))}[/bold yellow] ([green]{ai.get('confidence_percent')}% confidence[/green])\n"),
        Panel(Text.from_markup(f"[bold white]Cognitive Reasoner Summary:[/bold white]\n{markup_escape(str(ai.get('executive_summary')))}"), box=ROUNDED, border_style="cyan"),
        Text(""),
    ]

    trigger_table = Table(expand=True, box=SIMPLE_HEAVY, title="[bold red]PSYCHOLOGICAL COERCION VECTORS[/bold red]")
    trigger_table.add_column("Impact", width=10)
    trigger_table.add_column("Psychological Trigger", style="bold white")
    trigger_table.add_column("Observed Linguistic Cues", style="dim")

    for t in triggers:
        imp = t.get("impact", "MED")
        imp_color = "red" if imp == "CRITICAL" else "bright_red" if imp == "HIGH" else "yellow"
        trigger_table.add_row(f"[{imp_color}]{imp}[/{imp_color}]", t.get("trigger"), t.get("description"))

    left_items.append(trigger_table)

    layout["left"].update(Panel(
        Group(*left_items),
        title="[bold cyan]CatBERT INTENT INFERENCE & LINGUISTICS[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    is_synth = ai.get("synthetic_llm_detected", False)
    synth_badge = "[bold red]🚨 SYNTHETIC LLM LURE[/bold red]" if is_synth else "[bold green]👤 HUMAN AUTHORED[/bold green]"

    synth_text = f"""
[bold white]AI-SYNTHESIZED PHISHING DETECTION:[/bold white]
Status: {synth_badge}
[dim]Token perplexity & generative style metrics evaluated on CPU.[/dim]
"""
    mitig_table = Table(expand=True, box=ROUNDED, title="[bold yellow]INVESTIGATOR PLAYBOOK[/bold yellow]")
    mitig_table.add_column("#", justify="center", width=4)
    mitig_table.add_column("Forensic Recommendation", style="bold white")

    for idx, m in enumerate(mitigations, start=1):
        mitig_table.add_row(str(idx), m)

    layout["right"].update(Panel(
        Group(
            Panel(Text.from_markup(synth_text.strip()), box=ROUNDED, border_style="red" if is_synth else "green"),
            Text(""),
            mitig_table,
        ),
        title="[bold cyan]MITIGATION ACTION PLAN[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    return layout


# ==============================================================================
# TAB 4: HEX CARVER & ENTROPY
# ==============================================================================
def render_tab_4_hex(state: ForensicTUIState) -> Layout:
    """Tab 4: ANSI Hex Dump Viewer & Shannon Entropy Distribution."""
    layout = Layout()
    layout.split_row(
        Layout(name="carver", ratio=2),
        Layout(name="hexdump", ratio=3),
    )

    attachments = state.evidence.get("attachments", [])
    raw_bytes = state.evidence.get("raw_bytes", b"")

    carver_items: List[Any] = []
    total_ent = calculate_shannon_entropy(raw_bytes)
    carver_items.append(Text.from_markup(f"[bold white]Overall Stream Entropy:[/bold white] [bold cyan]{total_ent}/8.0[/bold cyan]"))
    carver_items.append(Text.from_markup(f"Distribution: {get_entropy_spectrum_bars(raw_bytes, num_blocks=24)}\n"))

    if attachments:
        att_table = Table(expand=True, box=ROUNDED, title="[bold yellow]CARVED ATTACHMENTS[/bold yellow]")
        att_table.add_column("File", style="bold white")
        att_table.add_column("Entropy", justify="center")
        att_table.add_column("Magic Type", style="cyan")

        for att in attachments:
            forensics = analyze_attachment_forensics(att)
            ent_val = forensics["entropy"]
            ent_color = "red" if ent_val >= 7.2 else "yellow" if ent_val >= 5.5 else "green"
            att_table.add_row(
                att.get("filename", "unnamed")[:22],
                f"[{ent_color}]{ent_val}[/{ent_color}]",
                forensics["magic_type"][:25],
            )
        carver_items.append(att_table)
    else:
        carver_items.append(Text.from_markup("[dim]No attachments found in RFC parts.[/dim]"))

    layout["carver"].update(Panel(
        Group(*carver_items),
        title="[bold cyan]SHANNON ENTROPY SPEEDOMETER[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    target_data = attachments[0].get("bytes", b"") if attachments else raw_bytes[:512]
    dump_lines = generate_hex_dump(target_data, max_bytes=288, offset_start=state.hex_offset)

    hex_table = Table(expand=True, box=SIMPLE)
    hex_table.add_column("Offset", style="dim cyan", width=10)
    hex_table.add_column("Hex Bytes (16 B/line)", style="bold yellow")
    hex_table.add_column("ASCII", style="bright_green", width=18)

    for line in dump_lines:
        hex_table.add_row(Text(line["offset"]), Text(line["hex"]), Text(line["ascii"]))

    layout["hexdump"].update(Panel(
        hex_table,
        title="[bold cyan]ANSI TERMINAL HEX DISASSEMBLER[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    return layout


# ==============================================================================
# TAB 5: SECTION 63 BSA 2023 CERTIFICATE (PDF / TEXT)
# ==============================================================================
def render_tab_5_bsa_cert(state: ForensicTUIState) -> Panel:
    """Tab 5: Court-Admissible Section 63 BSA 2023 PDF/Text Certificate."""
    cert_data = generate_bsa_certificate_data(state.evidence, case_id=state.case_id)
    cert_text = format_bsa_certificate_text(cert_data)
    syntax = Syntax(cert_text, "yaml", theme="monokai", line_numbers=True)

    return Panel(
        Group(
            Text.from_markup("[bold yellow]Section 63 Bharatiya Sakshya Adhiniyam (BSA 2023) Certificate Preview:[/bold yellow]"),
            Text.from_markup("[dim]Press [bold cyan][E][/bold cyan] to generate print-ready [bold green].cert.pdf[/bold green] + [bold green].cert.txt[/bold green] to ./forensic_exports/[/dim]\n"),
            syntax,
        ),
        title="[bold cyan]SECTION 63 BSA 2023 ELECTRONIC EVIDENCE CERTIFICATE[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    )


# ==============================================================================
# TAB 6: BATCH QUEUE
# ==============================================================================
def render_tab_6_batch(state: ForensicTUIState) -> Panel:
    """Tab 6: Batch Folder Triage Table."""
    if not state.batch_data:
        hint = f"""
[bold yellow]BATCH EVIDENCE FOLDER AUDITING ENGINE[/bold yellow]

Fast multi-file triage for seized storage media and bulk mailbox dumps.

[bold white]ACTIONS:[/bold white]
• Press [bold cyan][B][/bold cyan] to audit current directory ([bold yellow]{markup_escape(str(state.directory))}[/bold yellow])
• CLI Command: [bold cyan]python3 app.py --batch /media/cases/ --export-csv triage.csv[/bold cyan]
"""
        return Panel(Align.center(Text.from_markup(hint.strip())), title="[bold cyan]BATCH EVIDENCE TRIAGE QUEUE[/bold cyan]", box=ROUNDED, border_style="cyan")

    stats = state.batch_data.get("stats", {})
    results = state.batch_data.get("results", [])

    stats_bar = (
        f"[bold white]Total Scanned:[/bold white] {stats.get('total_files', 0)}  "
        f"[bold red]Critical:[/bold red] {stats.get('critical', 0)}  "
        f"[bold yellow]Suspicious:[/bold yellow] {stats.get('suspicious', 0)}  "
        f"[bold green]Clean:[/bold green] {stats.get('clean', 0)}"
    )

    table = Table(expand=True, box=ROUNDED)
    table.add_column("Score", justify="center", width=8)
    table.add_column("Evidence File", style="bold white", width=22)
    table.add_column("Verdict", width=18)
    table.add_column("Sender", style="cyan", width=25)
    table.add_column("Top Finding", style="dim")

    for r in results[:15]:
        score = r.get("risk_score", 0)
        color = "red" if score >= 75 else "yellow" if score >= 45 else "green"
        table.add_row(
            f"[{color}]{score}[/{color}]",
            Text(r.get("filename", "")[:20]),
            Text(r.get("verdict", "")),
            Text(r.get("sender", "")[:23]),
            Text(r.get("top_signal", "")[:30]),
        )

    return Panel(
        Group(
            Text.from_markup(stats_bar),
            Text(""),
            table,
        ),
        title=f"[bold cyan]BATCH EVIDENCE QUEUE ({len(results)} Files)[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    )


# ==============================================================================
# TAB 7: YARA & SNORT RULES
# ==============================================================================
def render_tab_7_rules(state: ForensicTUIState) -> Layout:
    """Tab 7: Auto-generated YARA and Snort Rules."""
    layout = Layout()
    layout.split_row(
        Layout(name="yara", ratio=1),
        Layout(name="snort", ratio=1),
    )

    yara_code = generate_yara_rule(state.evidence, state.threat)
    snort_code = generate_snort_rule(state.evidence, state.threat)

    layout["yara"].update(Panel(
        Syntax(yara_code, "c", theme="monokai", line_numbers=True),
        title="[bold cyan]YARA FILE RULE (Press [Y] to Export)[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    layout["snort"].update(Panel(
        Syntax(snort_code, "bash", theme="monokai", line_numbers=True),
        title="[bold cyan]SNORT / SURICATA NETWORK RULE (Press [S] to Export)[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    return layout


# ==============================================================================
# TAB 8: EXECUTIVE INCIDENT SUMMARY & EASY GUIDE (PRESENTATION MODE)
# ==============================================================================
def render_tab_8_summary_help(state: ForensicTUIState) -> Layout:
    """
    Tab 8: Executive Summary Card & Friendly User Guide.
    Designed for non-technical officers, legal counsel, and hackathon judges.
    """
    layout = Layout()
    layout.split_row(
        Layout(name="summary", ratio=3),
        Layout(name="guide", ratio=2),
    )

    meta = state.evidence.get("meta", {})
    sha256 = state.evidence.get("sha256", "0" * 64)
    threat = state.threat
    score = threat.get("risk_score", 0)
    score_color = "bright_red" if score >= 75 else "yellow" if score >= 45 else "green"
    ai = state.ai_review

    # Left Card: Executive Incident Summary (derived strictly from actual evidence)
    auth = threat.get("auth_matrix", {})
    alignment = auth.get("alignment", "UNKNOWN")
    attachments = state.evidence.get("attachments", [])
    signals = threat.get("signals", [])

    if alignment == "MISALIGNED":
        identity_line = (
            f"• [bold red]Spoofed Identity :[/bold red] Email claims to be from '{markup_escape(str(meta.get('from') or 'Unknown')[:35])}', "
            f"but return path redirects to '{markup_escape(str(meta.get('return_path') or 'N/A')[:35])}'."
        )
    else:
        identity_line = (
            f"• [bold green]Envelope Identity:[/bold green] From '{markup_escape(str(meta.get('from') or 'Unknown')[:35])}' "
            f"(Alignment: {markup_escape(str(alignment))})."
        )

    if attachments:
        att_names = ", ".join(markup_escape(str(a.get("filename", "unnamed"))) for a in attachments[:2])
        att_line = f"• [bold yellow]Attachments ({len(attachments)}):[/bold yellow] Carved {att_names}."
    else:
        att_line = "• [bold green]Attachments (0)  :[/bold green] No binary attachments present."

    if signals:
        ai_line = f"• [bold red]Threat Findings  :[/bold red] {markup_escape(str(ai.get('attack_vector', 'Suspicious')))} ({len(signals)} signal(s))."
    else:
        ai_line = f"• [bold green]Assessment       :[/bold green] {markup_escape(str(ai.get('attack_vector', 'Standard Informational Artifact')))} (No threat signals)."

    summary_items = [
        Text.from_markup(f"[bold white]Target Evidence :[/bold white] [cyan]{markup_escape(str(state.evidence.get('filename') or 'evidence.eml'))}[/cyan]"),
        Text.from_markup(f"[bold white]Evidence SHA-256:[/bold white] [green]{sha256[:20]}...{sha256[-10:]}[/green]"),
        Text.from_markup(f"[bold white]Forensic Verdict:[/bold white] [{score_color}]● {markup_escape(str(threat.get('verdict', 'UNKNOWN')))} (Threat Score: {score}/100)[/{score_color}]\n"),
        
        Text.from_markup("[bold bright_yellow]🧐 WHAT HAPPENED? (PLAIN LANGUAGE SUMMARY):[/bold bright_yellow]"),
        Text.from_markup(f"{identity_line}\n{att_line}\n{ai_line}\n"),
        
        Text.from_markup("[bold bright_cyan]⚖️ LEGAL ADMISSIBILITY (BSA 2023):[/bold bright_cyan]"),
        Text.from_markup("• Complies with [bold white]Section 63 of Bharatiya Sakshya Adhiniyam, 2023[/bold white]."),
        Text.from_markup(f"• Preserves zero-byte bitstream integrity with cryptographic hash lock.\n"),

        Text.from_markup("[bold bright_green]🛡️ RECOMMENDED NEXT ACTIONS:[/bold bright_green]"),
        Text.from_markup("1. Do NOT click links or execute attachments on endpoint."),
        Text.from_markup("2. Press [bold cyan][E][/bold cyan] to generate the Section 63 BSA PDF certificate for filing charge-sheet."),
        Text.from_markup("3. Press [bold cyan][Y][/bold cyan] to block this malicious campaign across enterprise firewalls."),
    ]

    layout["summary"].update(Panel(
        Group(*summary_items),
        title="[bold cyan]📌 EXECUTIVE INCIDENT SUMMARY (PRESENTATION MODE)[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    # Right Card: Friendly Navigation Shortcuts
    guide_text = """
[bold bright_yellow]🚀 QUICK WORKFLOW GUIDE:[/bold bright_yellow]

[bold white]Step 1: Browse Evidence[/bold white]
Use [bold cyan]↑ / ↓[/bold cyan] arrow keys in Tab 1, then press [bold cyan][Enter][/bold cyan] to load any seized email.

[bold white]Step 2: 1-Click Auto-Audit[/bold white]
Press [bold yellow][SPACE][/bold yellow] to run all forensic modules (Threat scoring, Hop trace, AI review, and Section 63 BSA PDF generation).

[bold white]Step 3: Export Legal Proof[/bold white]
Press [bold cyan][E][/bold cyan] anytime to generate print-ready [bold green].cert.pdf[/bold green] + [bold green].cert.txt[/bold green].

[bold bright_yellow]⌨️ KEYBOARD SHORTCUTS:[/bold bright_yellow]
  • [bold cyan]← / →[/bold cyan]     Flip views smoothly
  • [bold cyan]1 to 8[/bold cyan]    Jump directly to view
  • [bold cyan][SPACE][/bold cyan]   1-Click Full Auto-Audit
  • [bold cyan][E][/bold cyan]       Export Section 63 PDF
  • [bold cyan][O][/bold cyan]       Open file picker menu
  • [bold cyan][B][/bold cyan]       Batch audit folder
  • [bold cyan][A][/bold cyan]       Refresh CatBERT AI
  • [bold cyan][Q][/bold cyan]       Quit workstation
"""
    layout["guide"].update(Panel(
        Text.from_markup(guide_text.strip()),
        title="[bold cyan]💡 INVESTIGATOR CHEAT-SHEET[/bold cyan]",
        box=ROUNDED,
        border_style="cyan",
    ))

    return layout


def render_footer(state: ForensicTUIState) -> Panel:
    """Renders bottom action and status bar."""
    risk_score = state.threat.get("risk_score", 0)
    score_color = "bright_red" if risk_score >= 75 else "yellow" if risk_score >= 45 else "green"
    
    controls_bar = (
        f"[bold cyan]←/→[/bold cyan] Tabs  │  "
        f"[bold cyan]↑/↓ + Enter[/bold cyan] Load File  │  "
        f"[bold yellow][SPACE][/bold yellow] Auto-Audit  │  "
        f"[bold cyan][E][/bold cyan] BSA-63 PDF  │  "
        f"[bold cyan][8][/bold cyan] Summary Card  │  "
        f"[bold cyan][Q][/bold cyan] Quit"
    )
    content = Group(
        Text.from_markup(f"{state.status_msg}  [dim][Threat: {risk_score}/100][/dim]"),
        Text.from_markup(controls_bar),
    )
    return Panel(content, box=ROUNDED, border_style="blue", padding=(0, 1))


def build_full_layout(state: ForensicTUIState) -> Layout:
    """Constructs the complete layout."""
    layout = Layout()
    layout.split(
        Layout(name="header", size=3),
        Layout(name="nav", size=3),
        Layout(name="body", ratio=1),
        Layout(name="footer", size=4),
    )

    layout["header"].update(render_header(state))
    layout["nav"].update(render_navigation_bar(state.active_tab))
    layout["footer"].update(render_footer(state))

    if state.active_tab == 1:
        layout["body"].update(render_tab_1_command_deck(state))
    elif state.active_tab == 2:
        layout["body"].update(render_tab_2_hops(state))
    elif state.active_tab == 3:
        layout["body"].update(render_tab_3_catbert(state))
    elif state.active_tab == 4:
        layout["body"].update(render_tab_4_hex(state))
    elif state.active_tab == 5:
        layout["body"].update(render_tab_5_bsa_cert(state))
    elif state.active_tab == 6:
        layout["body"].update(render_tab_6_batch(state))
    elif state.active_tab == 7:
        layout["body"].update(render_tab_7_rules(state))
    elif state.active_tab == 8:
        layout["body"].update(render_tab_8_summary_help(state))

    return layout


def get_key_nonblocking() -> Optional[str]:
    """Reads a single keypress without blocking."""
    if not sys.stdin.isatty():
        return None
    rlist, _, _ = select.select([sys.stdin], [], [], 0.05)
    if rlist:
        try:
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                rlist2, _, _ = select.select([sys.stdin], [], [], 0.02)
                if rlist2:
                    seq = sys.stdin.read(2)
                    if seq == "[A":
                        return "UP"
                    elif seq == "[B":
                        return "DOWN"
                    elif seq == "[C":
                        return "RIGHT"
                    elif seq == "[D":
                        return "LEFT"
                    elif seq == "OP":
                        return "1"  # F1
                    elif seq == "OQ":
                        return "2"  # F2
                    elif seq == "OR":
                        return "3"  # F3
                    elif seq == "OS":
                        return "4"  # F4
                return "ESC"
            elif ch in ("\r", "\n"):
                return "ENTER"
            elif ch == " ":
                return "SPACE"
            elif ch == "\t":
                return "TAB"
            return ch
        except Exception:
            return None
    return None


def show_interactive_file_dialog(state: ForensicTUIState):
    """Shows a user-friendly numbered file selection prompt."""
    console.clear()
    table = Table(title="[bold cyan]📂 OPEN EVIDENCE FILE[/bold cyan]", box=ROUNDED)
    table.add_column("#", justify="center", style="bold yellow", width=4)
    table.add_column("Evidence Name", style="bold white", width=35)
    table.add_column("Size", style="cyan", width=12)
    table.add_column("Location / Source", style="dim")

    for idx, item in enumerate(state.evidence_items[:9], start=1):
        table.add_row(str(idx), item.name, item.size_str, "Disk Artifact" if not item.is_mock else "Built-in Case Study")

    console.print(table)
    console.print("\n[bold green]Choose [1-9] to open instantly, or type a custom file path (Press Enter to cancel):[/bold green] ", end="")
    sys.stdout.flush()

    user_input = input().strip()
    if not user_input:
        state.status_msg = "[dim]File open cancelled.[/dim]"
        return

    if user_input.isdigit():
        choice = int(user_input)
        if 1 <= choice <= len(state.evidence_items):
            chosen = state.evidence_items[choice - 1]
            state.reload_file(chosen.path)
            return

    if os.path.exists(user_input):
        state.reload_file(user_input)
    else:
        state.status_msg = f"[bold red]✖ File not found: {markup_escape(user_input)}[/bold red]"


def run_interactive_tui(state: ForensicTUIState):
    """Runs interactive full-screen event loop."""
    console.clear()
    is_tty = sys.stdin.isatty()
    old_settings = None

    if is_tty:
        old_settings = termios.tcgetattr(sys.stdin)
        tty.setcbreak(sys.stdin.fileno())

    try:
        with Live(build_full_layout(state), console=console, screen=True, refresh_per_second=8) as live:
            while True:
                live.update(build_full_layout(state))
                
                if not is_tty:
                    break

                key = get_key_nonblocking()
                if not key:
                    continue

                if key in {"q", "Q"}:
                    break
                elif key in {"1", "2", "3", "4", "5", "6", "7", "8"}:
                    state.active_tab = int(key)
                    state.status_msg = f"[dim]Switched to View {key}.[/dim]"
                elif key in {"RIGHT", "TAB"}:
                    state.next_tab()
                elif key == "LEFT":
                    state.prev_tab()
                elif key in {"UP", "k", "K"}:
                    state.move_file_selection(-1)
                elif key in {"DOWN", "j", "J"}:
                    state.move_file_selection(1)
                elif key == "ENTER":
                    state.load_selected_file()
                elif key == "SPACE":
                    state.run_auto_audit()
                elif key in {"p", "P"}:
                    state.active_tab = 8
                    state.status_msg = "[bold cyan]📌 Switched to Executive Summary Card.[/bold cyan]"
                elif key in {"a", "A"}:
                    state.refresh_ai()
                elif key in {"e", "E"}:
                    res = export_bsa_certificate(state.evidence, output_dir="./forensic_exports", case_id=state.case_id)
                    pdf_name = markup_escape(Path(res.get('pdf_path', 'cert.pdf')).name)
                    state.status_msg = f"[bold green]✔ Generated Section 63 BSA PDF Certificate: {pdf_name}[/bold green]"
                elif key in {"f", "F"}:
                    state.export_fir_draft()
                elif key in {"y", "Y", "s", "S"}:
                    res = export_threat_rules(state.evidence, state.threat, output_dir="./forensic_exports")
                    state.status_msg = f"[bold green]✔ Threat Rules exported to ./forensic_exports/[/bold green]"
                elif key in {"b", "B"}:
                    state.run_batch_scan(state.directory)
                elif key in {"o", "O"}:
                    if old_settings:
                        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old_settings)
                    show_interactive_file_dialog(state)
                    if is_tty and old_settings:
                        tty.setcbreak(sys.stdin.fileno())

    finally:
        if is_tty and old_settings:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old_settings)
        console.clear()
        console.print("[bold green]✔ SUDO SPANDR Forensic TUI session closed.[/bold green]\n")


def main():
    parser = argparse.ArgumentParser(
        prog="python3 app.py",
        description="🛡️ SUDO SPANDR TUI v2.4 - Standalone Terminal Forensic Engine (SIH #26106)\n"
                    "100% Offline Air-Gapped Email Forensic Reverse-Engineering & BSA-63 Certification Suite",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
SEQUENTIAL USAGE EXAMPLES:
  1. Interactive TUI (Load Evidence):
     python3 app.py "evidence.eml"

  2. Court Certificate Generation (Section 63 BSA 2023):
     python3 app.py --cert "evidence.eml" --officer "Inspector Sharma" --agency "Cyber Crime PS"

  3. AI Cognitive NLP Intent & Psychological Coercion:
     python3 app.py --ai "evidence.eml"

  4. High-Volume Batch Directory Triage:
     python3 app.py --batch /cases/incident_2026/ --export-csv triage_report.csv

  5. Automated Threat Rule Synthesis (YARA / Snort):
     python3 app.py --export-yara "evidence.eml" > rule.yar
     python3 app.py --export-snort "evidence.eml" > snort.rules

  6. Unix Pipe & STDIN Ingestion:
     cat raw_mail.eml | python3 app.py --stdin
"""
    )
    
    # Positional
    parser.add_argument("file", nargs="?", default=None, help="Path to evidence file (.eml, .msg, .pst) for interactive TUI")

    # Group: Headless Forensics & AI
    grp_analysis = parser.add_argument_group("🔍 Headless Forensics & Cognitive AI")
    grp_analysis.add_argument("--ai", action="store_true", help="Run CatBERT Cognitive Forensic Intent Analysis on target file")
    grp_analysis.add_argument("--stdin", action="store_true", help="Read raw email stream directly from STDIN pipe")

    # Group: Legal Admissibility (Section 63 BSA 2023)
    grp_legal = parser.add_argument_group("⚖️ Legal Admissibility (Section 63 BSA 2023)")
    grp_legal.add_argument("--cert", metavar="FILE", help="Generate Section 63 BSA 2023 PDF/Text Certificate for file")
    grp_legal.add_argument("--officer", default="Digital Forensic Examiner (Team SUDO SPANDR)", help="Investigating Officer name for BSA Certificate")
    grp_legal.add_argument("--agency", default="Digital Forensics Lab (Team SUDO SPANDR - AICTE SIH #26106)", help="Agency/Lab name for BSA Certificate")

    # Group: Threat Rule Generation
    grp_rules = parser.add_argument_group("🛡️ Threat Signature & Rule Compilation")
    grp_rules.add_argument("--export-yara", metavar="FILE", help="Generate YARA threat hunting rule for file")
    grp_rules.add_argument("--export-snort", metavar="FILE", help="Generate Snort network IDS rule for file")

    # Group: Batch Triage
    grp_batch = parser.add_argument_group("📁 High-Volume Batch Directory Triage")
    grp_batch.add_argument("--batch", "--batch-scan", metavar="DIR", dest="batch", help="Run batch forensic triage on directory of evidence files")
    grp_batch.add_argument("--export-csv", metavar="OUT_CSV", help="Export batch triage report to CSV file")

    args = parser.parse_args()

    # CLI Headless: AI Mode (supports file, --cert, or --stdin)
    if args.ai:
        if args.stdin:
            raw_stdin = sys.stdin.buffer.read()
            evidence = parse_email_evidence(raw_stdin, filename="stdin_stream.eml")
            target_label = "STDIN"
        else:
            target = args.file or args.cert
            if not target:
                console.print("[bold red]✖ --ai requires a target file or --stdin.[/bold red]")
                sys.exit(1)
            if not os.path.exists(target):
                console.print(f"[bold red]✖ File not found: {markup_escape(target)}[/bold red]")
                sys.exit(1)
            evidence = parse_email_evidence(target)
            target_label = Path(target).name

        threat = evaluate_forensic_threat_matrix(evidence)
        ai_res = perform_offline_cognitive_nlp_analysis(evidence, threat)
        console.print(f"[bold cyan]🤖 CatBERT NLP Forensic Analysis Result for {markup_escape(target_label)}:[/bold cyan]\n")
        console.print(f"[bold white]Engine:[/bold white] {markup_escape(str(ai_res['engine']))}")
        console.print(f"[bold white]Classified Intent:[/bold white] [yellow]{markup_escape(str(ai_res['attack_vector']))}[/yellow] ({ai_res['confidence_percent']}% confidence)")
        console.print(f"[bold white]Synthetic LLM Lure:[/bold white] {'[red]YES[/red]' if ai_res['synthetic_llm_detected'] else '[green]NO[/green]'}")
        console.print(f"\n[bold white]Executive Reasoner Assessment:[/bold white]\n{markup_escape(str(ai_res['executive_summary']))}\n")
        console.print("[bold yellow]Incident Mitigation Playbook:[/bold yellow]")
        for idx, s in enumerate(ai_res['mitigation_steps'], 1):
            console.print(f"  {idx}. {markup_escape(str(s))}")
        sys.exit(0)

    # CLI Headless: BSA Certificate Generator (PDF + TXT)
    if args.cert:
        if not os.path.exists(args.cert):
            console.print(f"[bold red]✖ File not found: {markup_escape(args.cert)}[/bold red]")
            sys.exit(1)
        evidence = parse_email_evidence(args.cert)
        paths = export_bsa_certificate(evidence, output_dir="./forensic_exports", officer_name=args.officer, agency_name=args.agency)
        console.print(f"[bold green]✔ Section 63 BSA Certificate Generated Successfully:[/bold green]")
        console.print(f"  • PDF Report : [cyan]{markup_escape(str(paths.get('pdf_path')))}[/cyan]")
        console.print(f"  • Plain Text : [cyan]{markup_escape(str(paths['txt_path']))}[/cyan]")
        console.print(f"  • JSON Data  : [cyan]{markup_escape(str(paths['json_path']))}[/cyan]")
        console.print(f"  • Checksum   : [cyan]{markup_escape(str(paths['sha_path']))}[/cyan]")
        sys.exit(0)

    # CLI Headless: YARA Export
    if args.export_yara:
        if not os.path.exists(args.export_yara):
            console.print(f"[bold red]✖ File not found: {markup_escape(args.export_yara)}[/bold red]")
            sys.exit(1)
        evidence = parse_email_evidence(args.export_yara)
        threat = evaluate_forensic_threat_matrix(evidence)
        yara_str = generate_yara_rule(evidence, threat)
        print(yara_str)
        sys.exit(0)

    # CLI Headless: Snort Export
    if args.export_snort:
        if not os.path.exists(args.export_snort):
            console.print(f"[bold red]✖ File not found: {markup_escape(args.export_snort)}[/bold red]")
            sys.exit(1)
        evidence = parse_email_evidence(args.export_snort)
        threat = evaluate_forensic_threat_matrix(evidence)
        snort_str = generate_snort_rule(evidence, threat)
        print(snort_str)
        sys.exit(0)

    # CLI Headless: Batch Mode
    if args.batch:
        console.print(f"[bold yellow]Scanning Evidence Folder:[/] {markup_escape(str(args.batch))}")
        batch_res = scan_evidence_directory(args.batch)
        if batch_res.get("error"):
            console.print(f"[bold red]✖ {markup_escape(str(batch_res['error']))}[/bold red]")
            sys.exit(1)
        
        stats = batch_res["stats"]
        console.print(f"\n[bold green]Scan Summary:[/bold green] {stats['total_files']} files | [red]{stats['critical']} Critical[/red] | [yellow]{stats['suspicious']} Suspicious[/yellow] | [green]{stats['clean']} Clean[/green]")
        
        if args.export_csv:
            csv_path = export_batch_to_csv(batch_res, args.export_csv)
            console.print(f"[bold green]✔ Batch CSV Report saved to:[/] {markup_escape(str(csv_path))}")
        sys.exit(0)

    # Ingestion Mode: STDIN, File, or Default Discovery
    if args.stdin:
        raw_stdin = sys.stdin.buffer.read()
        evidence_data = parse_email_evidence(raw_stdin, filename="stdin_stream.eml")
        state = ForensicTUIState(evidence_data, evidence_path="STDIN")
        if not sys.stdin.isatty():
            # Non-interactive pipe: print forensic summary directly to stdout
            console.print(render_header(state))
            console.print(render_tab_8_summary_help(state))
            sys.exit(0)
    elif args.file:
        if not os.path.exists(args.file):
            console.print(f"[bold red]✖ Evidence file not found: {markup_escape(args.file)}[/bold red]")
            sys.exit(1)
        evidence_data = parse_email_evidence(args.file)
        state = ForensicTUIState(evidence_data, evidence_path=args.file)
    else:
        # Auto-detect if evidence file exists in parent or current folder
        candidate_files = [
            "../Security alert (1).eml",
            "./Security alert (1).eml",
        ]
        found_path = None
        for cand in candidate_files:
            if os.path.exists(cand):
                found_path = cand
                break

        if found_path:
            evidence_data = parse_email_evidence(found_path)
            state = ForensicTUIState(evidence_data, evidence_path=found_path)
        else:
            evidence_data = parse_email_evidence(SAMPLE_RAW_EML, filename="urgent_wf.msg")
            state = ForensicTUIState(evidence_data, evidence_path="urgent_wf.msg")

    # Run Interactive TUI
    run_interactive_tui(state)


if __name__ == "__main__":
    main()
