"""
פריסת מסמכי קרן ל-Google Drive.

שני backends, נבדקים בסדר הזה:
  1. rclone — GOOGLE_DRIVE_RCLONE_REMOTE, למשל "Home_Computer:Fund_10".
     עובד headless (cron / systemd) ולא דורש mount. זהו ה-backend המועדף בלינוקס.
  2. העתקה לתיקייה מקומית — GOOGLE_DRIVE_DEPLOY_PATH, הנתיב שבו לקוח Drive
     (Drive for Desktop, או rclone mount) חושף את תיקיית היעד.

אם אף אחד מהם לא מוגדר — הפריסה מדולגת בשקט.

כישלון פריסה לעולם אינו מפיל את הבנייה (בנייה מלאה = ~שעתיים ו-~600K credits),
אבל הוא חייב להיות רועש: מדווח באדום ומוחזר False.
"""

import re
import shutil
import logging
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from config import settings

logger = logging.getLogger(__name__)
console = Console()

# Timeouts (seconds) for rclone subprocesses.
# The probe gets 120s, not 30s: rclone's built-in OAuth client shares one Google
# quota across all rclone users, so Drive routinely answers "rateLimitExceeded"
# and rclone's pacer backs off ~16s+ before retrying. A 30s cap turned that normal
# back-off into a spurious "deploy FAILED" (observed 2026-11-26: a 35.6s probe).
RCLONE_PROBE_TIMEOUT = 120
RCLONE_COPY_TIMEOUT = 300

# Remotes already probed successfully in this process. deploy-all deploys ~10
# folders; probing once instead of per folder avoids extra calls against the
# rate-limited quota (each extra call is another chance to be throttled).
_probed_remotes: set = set()

# "C:\..." / "D:/..." — a drive-letter path
_WINDOWS_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")

# (filename, destination) pairs for the summary table
Deployed = List[Tuple[str, str]]


class DeployError(RuntimeError):
    """Deployment could not be performed. Non-fatal for the build."""


def deploy_fund_docs(output_dir: Path) -> bool:
    """
    מעתיק קבצי .md מ-output_dir ל-Google Drive.

    Returns True on success (and when deployment is not configured at all),
    False when a configured deployment failed. Never raises.
    """
    remote = settings.GOOGLE_DRIVE_RCLONE_REMOTE
    deploy_root = settings.GOOGLE_DRIVE_DEPLOY_PATH

    if not remote and not deploy_root:
        return True

    try:
        if remote:
            deployed = _deploy_via_rclone(output_dir, remote)
            destination = remote
        else:
            deployed = _deploy_via_local_copy(output_dir, deploy_root)
            destination = str(deploy_root)
    except Exception as exc:
        _report_failure(exc)
        return False

    _report_success(deployed, destination)
    return True


# ====================================================================
# Backend: rclone
# ====================================================================

def _deploy_via_rclone(output_dir: Path, remote: str) -> Deployed:
    """Copy via `rclone`. May raise DeployError; caller handles it."""
    if not shutil.which("rclone"):
        raise DeployError(
            f"GOOGLE_DRIVE_RCLONE_REMOTE is set to '{remote}' but rclone is not "
            "installed or not on PATH. Install rclone, or unset the variable."
        )

    remote = remote.rstrip("/")
    if ":" not in remote:
        raise DeployError(
            f"GOOGLE_DRIVE_RCLONE_REMOTE must name an rclone remote, got '{remote}'. "
            "Expected the form 'RemoteName:path', e.g. 'Home_Computer:Fund_10'. "
            "List configured remotes with: rclone listremotes"
        )
    remote_name = remote.split(":", 1)[0]

    # Preflight against the remote ROOT (not the target subfolder, which may not
    # exist yet) so auth problems are reported as auth problems.
    if remote_name not in _probed_remotes:
        try:
            probe = subprocess.run(
                ["rclone", "lsd", f"{remote_name}:"],
                capture_output=True,
                text=True,
                timeout=RCLONE_PROBE_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            raise DeployError(
                f"rclone did not answer within {RCLONE_PROBE_TIMEOUT}s when probing "
                f"'{remote_name}:'. Usually Google Drive rate limiting or a network "
                "problem rather than an auth problem; the daily deploy will retry."
            )
        if probe.returncode != 0:
            raise DeployError(
                f"rclone cannot reach remote '{remote_name}:'.\n"
                f"{probe.stderr.strip()}\n"
                f"If the token is empty or expired, run:  rclone config reconnect {remote_name}:"
            )
        _probed_remotes.add(remote_name)

    # Mirror Fund_Docs/<INDEX>/<Q_YEAR>/ under the remote. rclone paths are
    # always forward-slash, hence as_posix().
    relative_subdir = output_dir.relative_to(settings.OUTPUT_DIR).as_posix()
    target_dir = f"{remote}/{relative_subdir}"

    deployed: Deployed = []

    # `rclone copy` creates missing remote directories and overwrites changed files.
    md_files = sorted(output_dir.glob("*.md"))
    if md_files:
        _run_rclone(
            ["rclone", "copy", str(output_dir), target_dir, "--include", "*.md"],
            remote_name=remote_name,
        )
        deployed.extend((src.name, f"{target_dir}/{src.name}") for src in md_files)

    # snapshot/*.html — קיים רק בריצות אחרי תכונה זו; תיקיית snapshot נעדרת
    # לגמרי ברבעונים ישנים יותר, ואז הבלוק הזה פשוט לא עושה כלום (0 שינוי
    # התנהגות לפריסות קיימות). דוח מרוכז אחד בטבלה, לא שורה לכל קובץ —
    # עם ~500 קבצים שורה-לכל-קובץ הייתה מציפה את הטבלה הקצרה של ה-.md.
    snapshot_dir = output_dir / "snapshot"
    html_files = sorted(snapshot_dir.glob("*.html")) if snapshot_dir.exists() else []
    if html_files:
        snapshot_target = f"{target_dir}/snapshot"
        _run_rclone(
            ["rclone", "copy", str(snapshot_dir), snapshot_target, "--include", "*.html"],
            remote_name=remote_name,
        )
        deployed.append((f"snapshot/ ({len(html_files)} files)", snapshot_target))

    # CHANGELOG.md lives at the deploy root. `copyto` (not `copy`) so the
    # destination filename is explicit.
    changelog_src = settings.OUTPUT_DIR / "CHANGELOG.md"
    if changelog_src.exists():
        changelog_dst = f"{remote}/CHANGELOG.md"
        _run_rclone(
            ["rclone", "copyto", str(changelog_src), changelog_dst],
            remote_name=remote_name,
        )
        deployed.append(("CHANGELOG.md", changelog_dst))

    return deployed


def _run_rclone(cmd: List[str], remote_name: str) -> None:
    """Run an rclone command, converting failure into a DeployError."""
    try:
        subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            timeout=RCLONE_COPY_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise DeployError(
            f"rclone timed out after {RCLONE_COPY_TIMEOUT}s: {' '.join(cmd)}"
        )
    except subprocess.CalledProcessError as exc:
        # rclone's stderr is the useful diagnostic.
        raise DeployError(
            f"rclone failed (exit {exc.returncode}): {' '.join(cmd)}\n"
            f"{(exc.stderr or '').strip()}\n"
            f"If this is an authorisation error, run:  rclone config reconnect {remote_name}:"
        )


# ====================================================================
# Backend: local directory copy
# ====================================================================

def _deploy_via_local_copy(output_dir: Path, deploy_root: Path) -> Deployed:
    """Copy to a locally-mounted Drive folder. May raise DeployError."""
    _validate_local_root(deploy_root)

    # Mirror: output_dir relative to Fund_Docs/ → under deploy_root
    relative_subdir = output_dir.relative_to(settings.OUTPUT_DIR)
    target_dir = deploy_root / relative_subdir
    target_dir.mkdir(parents=True, exist_ok=True)

    deployed: Deployed = []
    for src in sorted(output_dir.glob("*.md")):
        dst = target_dir / src.name
        shutil.copy2(src, dst)
        deployed.append((src.name, str(dst)))

    # snapshot/*.html — see the rclone backend for why this is gated on
    # existence (older quarters have no snapshot/ folder) and aggregated
    # into one summary row instead of one per file.
    snapshot_dir = output_dir / "snapshot"
    if snapshot_dir.exists():
        snapshot_html = sorted(snapshot_dir.glob("*.html"))
        if snapshot_html:
            snapshot_target_dir = target_dir / "snapshot"
            snapshot_target_dir.mkdir(parents=True, exist_ok=True)
            for src in snapshot_html:
                shutil.copy2(src, snapshot_target_dir / src.name)
            deployed.append((f"snapshot/ ({len(snapshot_html)} files)", str(snapshot_target_dir)))

    changelog_src = settings.OUTPUT_DIR / "CHANGELOG.md"
    if changelog_src.exists():
        changelog_dst = deploy_root / "CHANGELOG.md"
        shutil.copy2(changelog_src, changelog_dst)
        deployed.append(("CHANGELOG.md", str(changelog_dst)))

    return deployed


def _validate_local_root(deploy_root: Path) -> None:
    """
    Reject deploy roots that would quietly write somewhere useless.

    A Windows path on Linux is *relative* as far as pathlib is concerned, so
    mkdir(parents=True) would happily create a directory literally named
    'C:\\Users\\...' inside the repo and report success. Checked before any mkdir.
    """
    raw = str(deploy_root)

    # Most specific message first: a drive-letter path is also non-absolute here.
    if _WINDOWS_PATH_RE.match(raw) and sys.platform != "win32":
        raise DeployError(
            f"GOOGLE_DRIVE_DEPLOY_PATH is a Windows path ('{raw}') but this machine "
            f"is '{sys.platform}'. It would be treated as a relative path and create "
            "a stray folder inside the repository. Use GOOGLE_DRIVE_RCLONE_REMOTE "
            "instead, e.g. GOOGLE_DRIVE_RCLONE_REMOTE=Home_Computer:Fund_10"
        )

    if not deploy_root.is_absolute():
        raise DeployError(
            f"GOOGLE_DRIVE_DEPLOY_PATH must be an absolute path, got '{raw}'. "
            "A relative value would create a stray folder inside the repository."
        )

    # The parent must already exist — that is what proves Drive is actually
    # mounted. Only the leaf folder may be created.
    if not deploy_root.parent.exists():
        raise DeployError(
            f"Google Drive does not appear to be mounted: '{deploy_root.parent}' "
            f"does not exist, so '{raw}' cannot be a Drive folder. Mount Drive, "
            "or use GOOGLE_DRIVE_RCLONE_REMOTE instead."
        )


# ====================================================================
# Reporting
# ====================================================================

def _report_success(deployed: Deployed, destination: str) -> None:
    if not deployed:
        return

    console.print()
    table = Table(
        title="[bold green]Deployed to Google Drive[/bold green]",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("File", style="white")
    table.add_column("Destination", style="dim")
    for name, dst_path in deployed:
        table.add_row(name, dst_path)
    console.print(table)
    console.print(
        f"[green]✓[/green] {len(deployed)} file(s) deployed to "
        f"[cyan]{destination}[/cyan]"
    )
    logger.info(f"Deployed {len(deployed)} file(s) to {destination}")


def _report_failure(exc: Exception) -> None:
    """A failed deploy is non-fatal but must never be mistaken for success."""
    logger.error(f"Google Drive deploy FAILED: {exc}")
    console.print()
    console.print(
        Panel(
            f"{exc}\n\n"
            "[dim]The build itself succeeded — only the Google Drive copy failed.\n"
            "Re-run the deploy alone (no API credits) with:\n"
            "  python build_fund.py --index <INDEX> --deploy-only[/dim]",
            title="[bold red]✗ Google Drive deploy FAILED[/bold red]",
            border_style="red",
        )
    )
