import json
import os
from pathlib import Path
import smtplib
from email.message import EmailMessage

ROOT = Path(__file__).resolve().parent.parent
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"
LATEST_FILE = DIST_ARTICLES_DIR / "latest.json"


def _resolve_target_dir() -> Path:
  if LATEST_FILE.exists():
    try:
      latest_data = json.loads(LATEST_FILE.read_text(encoding="utf-8")) or {}
      rel_dir = latest_data.get("latest_article_dir")
      if rel_dir:
        candidate = ROOT / str(rel_dir)
        if candidate.exists():
          return candidate
    except Exception:
      pass

  subdirs = sorted(
      [p for p in DIST_ARTICLES_DIR.iterdir() if p.is_dir()],
      key=lambda p: p.stat().st_mtime,
      reverse=True,
  )
  if not subdirs:
    raise FileNotFoundError(
        "dist/articles ফোল্ডারে কোনো প্রস্তুতকৃত আর্টিকেল পাওয়া যায়নি। আগে"
        " prepare_article.py চালান।"
    )
  return subdirs[0]


def publish_latest_article(dry_run: bool = False) -> dict:
  article_dir = _resolve_target_dir()
  post_json_path = article_dir / "blogger_post.json"
  post_html_path = article_dir / "blogger_post.html"

  if post_json_path.exists():
    payload = json.loads(post_json_path.read_text(encoding="utf-8")) or {}
    title = str(payload.get("title") or article_dir.name).strip()
    html_body = str(payload.get("html") or "").strip()
    labels = payload.get("labels") if isinstance(payload.get("labels"), list) else []
  elif post_html_path.exists():
    title = article_dir.name.replace("-", " ").title()
    html_body = post_html_path.read_text(encoding="utf-8").strip()
    labels = ["RMG Basic"]
  else:
    raise FileNotFoundError(
        f"{article_dir} ফোল্ডারে blogger_post.json বা blogger_post.html নেই।"
    )

  if not html_body:
    raise ValueError("পোস্ট করার মতো HTML কনটেন্ট খালি।")

  # Blogger Email-to-Post-এ Subject লাইনে লেবেল যুক্ত করতে চাইলে: Title / label1, label2
  clean_labels = [str(x).strip() for x in labels if str(x).strip()]
  subject = (
      f"{title} / {', '.join(clean_labels[:5])}" if clean_labels else title
  )

  smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip()
  smtp_port = int(os.environ.get("SMTP_PORT", "587").strip())
  smtp_user = os.environ.get("SMTP_USER", "").strip()
  smtp_pass = os.environ.get("SMTP_PASS", "").strip()
  blogger_to = os.environ.get("BLOGGER_POST_EMAIL", "").strip()

  result = {
      "article_dir": str(article_dir.relative_to(ROOT)),
      "title": title,
      "subject": subject,
      "to": blogger_to,
      "dry_run": dry_run,
  }

  if dry_run:
    print("[DRY RUN] Blogger post prepared:")
    print(f"  Subject: {subject}")
    print(f"  To: {blogger_to or '<BLOGGER_POST_EMAIL not set>'}")
    print(f"  HTML length: {len(html_body)} chars")
    return result

  missing = [
      name
      for name, val in [
          ("SMTP_USER", smtp_user),
          ("SMTP_PASS", smtp_pass),
          ("BLOGGER_POST_EMAIL", blogger_to),
      ]
      if not val
  ]
  if missing:
    raise RuntimeError(
        f"প্রয়োজনীয় Environment Variable / Secret অনুপস্থিত: {', '.join(missing)}"
    )

  msg = EmailMessage()
  msg["Subject"] = subject
  msg["From"] = smtp_user
  msg["To"] = blogger_to
  msg.set_content("This post was generated in HTML format for RMG Basic.")
  msg.add_alternative(html_body, subtype="html")

  with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
    server.starttls()
    server.login(smtp_user, smtp_pass)
    server.send_message(msg)

  print(f"[RMG Basic] Published to Blogger: {title}")
  return result


if __name__ == "__main__":
  is_dry_run = os.environ.get("DRY_RUN", "").strip().lower() in {
      "1",
      "true",
      "yes",
  }
  publish_latest_article(dry_run=is_dry_run)
