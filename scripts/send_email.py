#!/usr/bin/env python3
"""Zero-dependency Gmail/SMTP HTML+text email sender for GitHub Actions reports.

Requires GitHub Actions Secret:
  - SMTP_PASS: 16-char Gmail App Password (https://myaccount.google.com/apppasswords)
Optional env vars:
  - SMTP_USER (default: wangzilong19950329@gmail.com)
  - EMAIL_TO  (default: SMTP_USER)
  - SMTP_HOST (default: smtp.gmail.com)
  - SMTP_PORT (default: 465)

If SMTP_PASS is not set, skips gracefully without failing the workflow.
"""

from __future__ import annotations

import html
import os
import re
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

DEFAULT_EMAIL = "wangzilong19950329@gmail.com"


def _md_inline(text: str) -> str:
    s = html.escape(text)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`([^`]+)`", r'<code style="background:#f3f4f6;padding:1px 4px;border-radius:3px;font-family:monospace;font-size:12px;">\1</code>', s)
    return s


def markdown_to_email_html(md: str, title: str) -> str:
    """Convert our structured Markdown report (headings, lists, GFM tables) into crisp email HTML."""
    lines = md.strip().splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue
        if line.startswith("# "):
            out.append(f'<h1 style="font-size:18px;margin:0 0 12px;color:#111827;border-bottom:2px solid #2563eb;padding-bottom:6px;">{_md_inline(line[2:])}</h1>')
            i += 1
        elif line.startswith("## "):
            out.append(f'<h2 style="font-size:15px;margin:18px 0 8px;color:#1f2937;">{_md_inline(line[3:])}</h2>')
            i += 1
        elif line.startswith("### "):
            out.append(f'<h3 style="font-size:13px;margin:14px 0 6px;color:#374151;">{_md_inline(line[4:])}</h3>')
            i += 1
        elif line.startswith("> "):
            out.append(f'<div style="border-left:3px solid #2563eb;background:#f8fafc;padding:8px 12px;margin:8px 0;font-size:12px;color:#475569;">{_md_inline(line[2:])}</div>')
            i += 1
        elif line.startswith("- "):
            items = []
            while i < len(lines) and lines[i].lstrip().startswith("- "):
                items.append(f'<li style="margin:4px 0;">{_md_inline(lines[i].lstrip()[2:])}</li>')
                i += 1
            out.append(f'<ul style="margin:6px 0 10px;padding-left:20px;font-size:13px;color:#1f2937;">{"".join(items)}</ul>')
        elif line.startswith("|") and i + 1 < len(lines) and set(lines[i + 1].replace("|", "").replace(":", "").replace("-", "").strip()) == set():
            headers = [c.strip() for c in line.strip("|").split("|")]
            i += 2
            body_rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip("|").split("|")]
                body_rows.append(cells)
                i += 1
            th_html = "".join(
                f'<th style="padding:7px 8px;background:#f1f5f9;border:1px solid #e2e8f0;text-align:left;font-size:12px;color:#334155;white-space:nowrap;">{_md_inline(h)}</th>'
                for h in headers
            )
            tr_html = []
            for r_idx, row in enumerate(body_rows):
                bg = "#ffffff" if r_idx % 2 == 0 else "#f8fafc"
                tds = "".join(
                    f'<td style="padding:6px 8px;border:1px solid #e2e8f0;font-size:12px;color:#0f172a;background:{bg};">{_md_inline(c)}</td>'
                    for c in row
                )
                tr_html.append(f"<tr>{tds}</tr>")
            out.append(
                '<div style="overflow-x:auto;margin:8px 0 14px;">'
                '<table style="border-collapse:collapse;width:100%;min-width:560px;">'
                f"<thead><tr>{th_html}</tr></thead><tbody>{''.join(tr_html)}</tbody></table></div>"
            )
        else:
            out.append(f'<p style="margin:6px 0;font-size:13px;color:#1f2937;line-height:1.6;">{_md_inline(line)}</p>')
            i += 1

    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:16px;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,sans-serif;">'
        '<div style="max-width:760px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;padding:20px;">'
        + "\n".join(out)
        + '<div style="margin-top:20px;padding-top:10px;border-top:1px solid #e2e8f0;font-size:12px;color:#475569;">'
        + '🔗 <strong>在线交互驾驶舱：</strong><a href="https://wangzilong19950329-spec.github.io/ai-ab-tracker-2027/" style="color:#2563eb;">https://wangzilong19950329-spec.github.io/ai-ab-tracker-2027/</a><br/>'
        + f'<span style="font-size:11px;color:#64748b;">自动发送自 GitHub Actions 云端追踪仓库 (ai-ab-tracker-2027) · {html.escape(title)} · 仅供方法论实证参考，不构成投资建议。</span>'
        + "</div></div></body></html>"
    )


def send_report_email(subject: str, markdown_body: str) -> bool:
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    if not smtp_pass:
        print("EMAIL_SKIP: SMTP_PASS secret not set; skipping email dispatch.")
        return False

    smtp_user = os.environ.get("SMTP_USER", "").strip() or DEFAULT_EMAIL
    email_to = os.environ.get("EMAIL_TO", "").strip() or smtp_user
    smtp_host = os.environ.get("SMTP_HOST", "").strip() or "smtp.gmail.com"
    smtp_port = int(os.environ.get("SMTP_PORT", "465").strip() or "465")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"AI 产业链双框架追踪 <{smtp_user}>"
    msg["To"] = email_to

    msg.attach(MIMEText(markdown_body, "plain", "utf-8"))
    msg.attach(MIMEText(markdown_to_email_html(markdown_body, subject), "html", "utf-8"))

    context = ssl.create_default_context()
    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, context=context, timeout=20) as server:
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, [e.strip() for e in email_to.split(",") if e.strip()], msg.as_string())
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
            server.starttls(context=context)
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, [e.strip() for e in email_to.split(",") if e.strip()], msg.as_string())

    print(f"EMAIL_SENT: '{subject}' -> {email_to}")
    return True
